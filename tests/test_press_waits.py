"""TD-4141, design §4.4c *A wait each home answers from its own log*: two homes on one bare origin, each with a
witness log and host file of its own. A home that does not do the repo's shared work reads its own log's `host-log`
gates and lifts what it answers; a live check that waited on a press is offered first where the press was made. The
reader is the pinned agent-cadence's own `hostlog.py`, the writer its `ledger.py`, the forge the fake `gh`."""

# ruff: noqa: F811 — the imported fixtures are named again as arguments
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import park_ticks, pinned_script
from test_gate_sweep import WITNESSED_TABLE, _git, _prs, real, repo  # noqa: F401 — the fixtures

from sessionorc import cadence, gatesweep, witness
from shiftlead import cli, homes, stage_pass, stage_start, stage_tick

pytestmark = pytest.mark.unit

TODAY = date(2026, 11, 8)
NOW = datetime(2026, 11, 8, 6, 7, tzinfo=UTC)
PRESSED = datetime(2026, 11, 5, 1, 0, tzinfo=UTC)  # the day after the gate was added: it counts


def _entry(tid: str, gate: str, section: str, kind: str = "", team: str = "") -> str:
    head = f"## {tid}: Waits\n\n**Priority:** Low\n**Added:** 2026-11-01\n**Status:** Open\n"
    head += (f"**Kind:** {kind}\n" if kind else "") + (f"**Team:** {team}\n" if team else "")
    return head + (
        f"**Blocked by:** {gate}\n\n**Why:** w.\n\n{section}**Fix:** f.\n\n**Log:**\n- 2026-11-04: gate added: {gate}\n"
    )


def _press(tid: str, times: int = 1, **kw: str) -> str:
    many = f" times {times}" if times > 1 else ""
    section = (
        "**Event (applied):** the person applies ao-grind.\n"
        f'check: host-log witnessed kind press{many} "apply ao-grind"\n\n'
    )
    return _entry(tid, "event (applied)", section, **kw)


@dataclass
class Box:
    """One home: its checkout, and the store its witness log and host file are in."""

    name: str
    root: Path
    store: Path

    def press(self, at: datetime = PRESSED, kind: str = "press", text: str = "apply ao-grind") -> str:
        got = witness.append(kind, "o/r", text, at=at, root=self.store)
        assert got is not None
        return got["id"]

    def sweep(self, now: datetime = NOW, **kw) -> dict:
        _git("-C", str(self.root), "fetch", "-q", "origin")
        got, why = gatesweep.host_log_sweep(
            self.root,
            today_utc=now.date(),
            by=gatesweep.by_token(self.name),
            host={"repo": "o/r", "visibility": "private", "host_file": self.store / witness.HOST_FILE},
            login="me",
            now=now,
            **kw,
        )
        assert why is None, why
        return got

    def merge(self, branch: str) -> None:
        for args in (("fetch", "-q", "origin"), ("checkout", "-q", "main"), ("reset", "-q", "--hard", "origin/main")):
            _git("-C", str(self.root), *args)
        _git("-C", str(self.root), "merge", "-q", "--no-ff", "-m", "merge", f"origin/{branch}")
        _git("-C", str(self.root), "push", "-q", "origin", "main")


def _commit(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).write_text(text)
    _git("-C", str(root), "add", "-A")
    _git("-C", str(root), "commit", "-q", "-m", "more")
    _git("-C", str(root), "push", "-q", "origin", "main")


def _heads(root: Path) -> list[str]:
    bare = root.parent / f"{root.name}-origin.git"
    return sorted(_git("--git-dir", str(bare), "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


@pytest.fixture
def boxes(repo, monkeypatch, tmp_path) -> tuple[Box, Box]:
    """The sweep's scratch repo (TD-7 a passing `pr-merged` gate, TD-8 the person's) with a press gate and a date
    gate, cloned for a second home; `hostlog.py` is the pinned one."""
    root, ran = repo
    hostlog, others = pinned_script("hostlog.py"), cadence.command

    def command(where, word, script, *args):
        if script == "hostlog.py":
            return [sys.executable, str(hostlog), *args], None
        return others(where, word, script, *args)

    monkeypatch.setattr(cadence, "command", command)
    monkeypatch.setattr(cadence, "pinned", lambda _root: True)
    monkeypatch.setattr(cadence, "tree", lambda _root: (hostlog.parents[1], None))
    _git("-C", str(root), "config", "user.name", "t")
    _git("-C", str(root), "config", "user.email", "t@example.com")
    until = _entry("TD-10", "until 2026-11-02", "")
    _commit(root, {"docs/ledger/TD-9.md": _press("TD-9"), "docs/ledger/TD-10.md": until})
    _commit(root, {"docs/ledger/log-sources.toml": WITNESSED_TABLE})
    other = tmp_path / "b"
    bare = root.parent / f"{root.name}-origin.git"
    _git("clone", "-q", str(bare), str(other))
    _git("-C", str(other), "config", "user.name", "t")
    _git("-C", str(other), "config", "user.email", "t@example.com")
    made = []
    for name, where in (("alpha", root), ("beta box", other)):
        store = tmp_path / f"home-{name[0]}"
        (store / "witnessed").mkdir(parents=True)
        witness.ensure_start(datetime(2026, 11, 1, tzinfo=UTC), root=store / "witnessed")
        assert witness.ensure_host_file(store)
        made.append(Box(name, where, store))
    return made[0], made[1]


@pytest.fixture(autouse=True)
def _witness_root(monkeypatch):
    """`witness.append(..., root=<store>)` writes into that store's `witnessed/`, as the home's own does."""
    real_append = witness.append

    def append(kind, repo_, text, at=None, root=None):
        return real_append(kind, repo_, text, at=at, root=None if root is None else Path(root) / "witnessed")

    monkeypatch.setattr(witness, "append", append)


# -- the sweep ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("pressed", [0, 1], ids=["on the first", "on the second"])
def test_a_press_on_one_home_alone_is_lifted_by_that_homes_sweep_and_frees_the_entry_for_both(boxes, pressed, repo):
    here, there = boxes[pressed], boxes[1 - pressed]
    record = here.press()
    assert there.sweep()["lifts"] == [], "its log has none"
    got = here.sweep()
    assert got["lifts"] == [
        {"id": "TD-9", "gate": "event (applied)", "kind": "event", "evidence": f"witnessed/{record}"}
    ]
    assert got["stuck"] == []
    # nothing else: no other check, no `until`, no board and no record, though each is owed
    assert [h for h in _heads(boxes[0].root) if h != "main"] == [gatesweep.lifts_branch(NOW.date(), NOW)]
    assert [c for c in repo[1] if c[0] == "event_checks.py"] == []
    [pr] = _prs(boxes[0].root).values()
    assert "TD-10" not in pr["body"] and "TD-7" not in pr["body"]
    here.merge(gatesweep.lifts_branch(NOW.date(), NOW))
    assert there.sweep()["checks"] == [], "read as free once the lift has merged"
    assert gatesweep.host_log_gates((here.root / "docs" / "ledger" / "TD-9.md").read_text()) == []
    log = (here.root / "docs" / "ledger" / "TD-9.md").read_text()
    by = gatesweep.by_token(here.name)
    assert f"gate lifted: event (applied) — by {by}; host-log passed; witnessed/{record}" in log


@pytest.mark.parametrize("at_once", [False, True], ids=["one after the other", "at once, one branch name"])
def test_what_both_homes_witnessed_is_lifted_once(boxes, monkeypatch, at_once):
    a, b = boxes
    a.press()
    b.press()
    saved: dict[str, dict] = {}

    def save(branch: str, entry) -> None:
        saved.pop(branch, None) if entry is None else saved.__setitem__(branch, entry)

    a.sweep()
    first = gatesweep.lifts_branch(NOW.date(), NOW)
    if at_once:  # the second read the open pull requests before the first's was there
        monkeypatch.setattr(gatesweep, "open_rows", lambda _root: [])
    b.sweep(save=save)
    if not at_once:
        assert len(_prs(a.root)) == 1 and saved == {}
        return
    second = gatesweep.lifts_branch(NOW.date(), NOW.replace(minute=8))
    assert sorted(p["head"] for p in _prs(a.root).values()) == [first, second]
    assert list(saved) == [second], "the name the push gave up is no entry of this home's"
    a.merge(first)
    assert b.sweep()["lifts"] == [], "written again without that gate, none is left: closed by the lifts pass"


def test_three_presses_split_between_two_homes_are_not_three(boxes):
    a, b = boxes
    _commit(a.root, {"docs/ledger/TD-9.md": _press("TD-9", times=3)})
    a.press(), a.press(PRESSED.replace(hour=2)), b.press()
    assert a.sweep()["lifts"] == [] and b.sweep()["lifts"] == []
    a.press(PRESSED.replace(hour=3))
    assert [x["id"] for x in a.sweep()["lifts"]] == ["TD-9"]


def test_a_reading_of_error_and_a_refused_lift_are_kept_as_stuck(boxes, monkeypatch):
    a, _ = boxes
    a.press()

    def refused(*_a):
        raise gatesweep.SweepError("ledger.py lift: no")

    with monkeypatch.context() as m:
        m.setattr(gatesweep, "_write_lift", refused)
        assert a.sweep()["stuck"] == [{"id": "TD-9", "gate": "event (applied)", "why": "ledger.py lift: no"}]
    monkeypatch.setattr(gatesweep, "host_log", lambda *_a, **_k: {"outcome": "error", "evidence": None, "why": "w"})
    assert a.sweep()["stuck"] == [{"id": "TD-9", "gate": "event (applied)", "why": "w"}]


def test_what_was_stuck_stays_while_the_forge_cannot_be_asked(boxes, monkeypatch):
    a, _ = boxes
    a.press()

    def refused(*_a):
        raise gatesweep.SweepError("ledger.py lift: no")

    def down(*_a, **_k):
        raise gatesweep.SweepError("gh pr list: no answer")

    with monkeypatch.context() as m:
        m.setattr(gatesweep, "_write_lift", refused)
        before = a.sweep()["stuck"]
    with monkeypatch.context() as m:
        m.setattr(gatesweep, "open_rows", down)
        assert a.sweep(stuck_before=before)["stuck"] == before
        assert a.sweep()["stuck"] == [], "an outage alone is no case of stuck"
    assert a.sweep(stuck_before=before)["stuck"] == [], "lifted: clear of it"


def test_a_refused_lift_is_kept_where_the_push_of_the_others_then_fails(boxes, monkeypatch):
    a, _ = boxes
    _commit(a.root, {"docs/ledger/TD-11.md": _press("TD-11")})
    a.press()
    write = gatesweep._write_lift

    def one_refused(tree, x, by):
        if x["id"] == "TD-9":
            raise gatesweep.SweepError("ledger.py lift: no")
        write(tree, x, by)

    def unpushed(*_a, **_k):
        raise gatesweep.SweepError("git push: no answer")

    monkeypatch.setattr(gatesweep, "_write_lift", one_refused)
    monkeypatch.setattr(gatesweep, "_ship", unpushed)
    assert a.sweep()["stuck"] == [{"id": "TD-9", "gate": "event (applied)", "why": "ledger.py lift: no"}]


def test_ao_repo_homes_prints_what_this_home_could_not_lift():
    stuck = [{"id": "TD-9", "gate": "event (applied)", "why": "the source is private"}]
    lines = cli._home_lines({"repo": "r", "homes": [], "unlisted": [], "stuck": stuck})
    assert "  TD-9 waits on something this machine saw, and could not be lifted: the source is private" in lines


# -- the home's tick ----------------------------------------------------------------------------------------


@pytest.fixture
async def parked(agent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(gatesweep, "eligible", lambda _root: (True, None))

    async def args(_root):
        return {"repo": "o/r"}

    async def lifts(_root, _again):
        return {}

    monkeypatch.setattr(agent, "_host_log_args", args)
    monkeypatch.setattr(agent, "_lift_sweep_args", lifts)
    return agent


def _answers(monkeypatch, agent, ours, held=None, got=None):
    ran: list[str] = []

    async def does(_root):
        return ours

    async def why(_repo):
        return held

    def half(root, **kw):
        ran.append("half")
        return got or {"checks": [], "lifts": [], "stuck": [], "applied": [], "to_file": {}, "to_close": {}}, None

    def full(root, others, **kw):
        ran.append("full")
        return {"checks": [], "lifts": [], "to_file": {}, "to_close": {}, "applied": []}, None

    monkeypatch.setattr(agent, "_does_shared_work", does)
    monkeypatch.setattr(agent, "_homes_held_why", why)
    monkeypatch.setattr(gatesweep, "host_log_sweep", half)
    monkeypatch.setattr(gatesweep, "sweep", full)
    return ran


async def test_a_home_without_the_shared_work_reads_its_log_once_a_day_on_a_repo_with_no_team(parked, monkeypatch):
    root, today = "/r/shiftlead", date(2026, 11, 8)
    stuck = {"checks": [], "lifts": [], "applied": [], "to_file": {}, "to_close": {}}
    stuck["stuck"] = [{"id": "TD-9", "gate": "event (applied)", "why": "w"}]
    ran = _answers(monkeypatch, parked, False, got=stuck)
    parked._repos[root] = {}
    await parked._sweep_pass(today)
    await parked._sweep_pass(today)
    assert ran == ["half"] and parked._repos[root]["host_log_stuck"] == stuck["stuck"]
    # given the shared work after its own reading, or a push of the live tag: no second reading that day
    parked._live_ref_moved([root])
    assert parked._swept_on[root] == today and parked._swept_in_half(root)
    # it sweeps in full the next day, which leaves nothing stuck of the half
    full = _answers(monkeypatch, parked, True)
    await parked._sweep_pass(date(2026, 11, 9))
    assert full == ["full"] and parked._repos[root]["host_log_stuck"] == []


@pytest.mark.parametrize(("ours", "held"), [(False, "held back"), (None, None)], ids=["held back", "origin not asked"])
async def test_a_home_held_back_or_unable_to_ask_origin_begins_nothing_and_tries_again(parked, monkeypatch, ours, held):
    root, today = "/r/shiftlead", date(2026, 11, 8)
    ran = _answers(monkeypatch, parked, ours, held)
    parked._repos[root] = {}
    await parked._sweep_pass(today)
    assert ran == [] and root not in parked._swept_on
    ran = _answers(monkeypatch, parked, False)  # held back no more: what its log holds is read
    await parked._sweep_pass(today)
    assert ran == ["half"] and parked._swept_on[root] == today


async def test_a_live_tag_pushed_while_the_log_is_read_brings_no_second_reading(parked, monkeypatch):
    root, today = "/r/shiftlead", date(2026, 11, 8)
    ran = _answers(monkeypatch, parked, False)
    half = gatesweep.host_log_sweep

    def pushed(at, **kw):
        parked._live_ref_moved([at])
        return half(at, **kw)

    monkeypatch.setattr(gatesweep, "host_log_sweep", pushed)
    parked._repos[root] = {}
    await parked._sweep_pass(today)
    await parked._sweep_pass(today)
    assert ran == ["half"] and root not in parked._resweep


async def test_a_home_already_held_back_reads_no_branch_on_each_tick(parked, monkeypatch):
    root, today = "/r/shiftlead", date(2026, 11, 8)
    ran = _answers(monkeypatch, parked, False)
    asked: list[str] = []

    async def why(repo):
        asked.append(repo)

    monkeypatch.setattr(parked, "_homes_held_why", why)
    monkeypatch.setattr(parked, "_homes_held_now", lambda _repo: "standing aside")
    parked._repos[root] = {}
    for _ in range(3):
        await parked._sweep_pass(today)
    assert ran == [] and asked == [] and root not in parked._swept_on


async def test_the_tick_hands_the_reading_what_was_stuck_before(parked, monkeypatch):
    root, before = "/r/shiftlead", [{"id": "TD-9", "gate": "event (applied)", "why": "w"}]
    _answers(monkeypatch, parked, False)
    handed: list = []

    def half(_root, stuck_before, **_kw):
        handed.append(stuck_before)
        return {"checks": [], "lifts": [], "stuck": stuck_before, "applied": [], "to_file": {}, "to_close": {}}, None

    monkeypatch.setattr(gatesweep, "host_log_sweep", half)
    parked._repos[root] = {"host_log_stuck": before}
    await parked._sweep_pass(date(2026, 11, 8))
    assert handed == [before] and parked._repos[root]["host_log_stuck"] == before


# -- which home offers a live check -------------------------------------------------------------------------

LIFTED = "- 2026-11-05: gate lifted: event (applied) — by beta-box; host-log passed; witnessed/w-1\n"


def _check(lifted: str = LIFTED, **kw) -> str:
    return _press("TD-9", kind="live-check", **kw).replace("**Blocked by:** event (applied)\n", "") + lifted


def _theirs(*started: str) -> dict:
    return {"beta box": {"teams": {t: {"started": "2026-11-01T00:00:00Z"} for t in started} or {"bo": {}}}}


def _offer(text: str, me: str = "alpha", held: tuple = (), others: dict | None = None, today: date = TODAY):
    others = _theirs("bo") if others is None else others
    return homes.press_offer(text, me=me, held=held, others=others, today=today)


def test_a_check_is_offered_where_the_press_was_made_and_elsewhere_from_the_eighth_day():
    assert _offer(_check()) == homes.PressOffer(False, "beta box"), "the second's name has a space"
    assert _offer(_check(), me="beta box", held=("w-1",), others={"alpha": {}}) == homes.PressOffer()
    assert not _offer(_check(), today=date(2026, 11, 12)).may, "the seventh day after the lift"
    assert _offer(_check(), today=date(2026, 11, 13)) == homes.PressOffer(True, "beta box")
    assert _offer(_check(), others=_theirs()).may, "no started team"
    assert _offer(_check(), others={}) == homes.PressOffer(True, "beta-box"), "no longer listed"
    assert _offer(_check(team="alpha-team")).may, "a Team: line is its team's home's, decided elsewhere"


@pytest.mark.parametrize(
    "text",
    [
        _check("- 2026-11-05: gate lifted: event (applied) — by beta-box; host-log passed; witnessed/w-1\n").replace(
            "kind press ", ""
        ),
        _check().replace("kind press", "kind precheck-fail"),
        _check().replace("**Event (applied):**", "**Gone:**"),
        _check('- 2026-11-05: gate lifted: event (applied) — by paul; answer "it did"\n'),
        _check(""),
    ],
    ids=["no kind", "a failed precheck", "no section", "lifted by an answer", "never lifted"],
)
def test_a_check_that_waited_on_no_press_is_offered_by_either(text):
    assert _offer(text) == homes.PressOffer()


@pytest.mark.parametrize("theirs", ["box", "beta box"], ids=["named as this one", "named apart"])
def test_two_homes_of_one_name_keep_the_order(theirs):
    mine = "box" if theirs == "box" else "alpha"
    files = {
        "aaaa1111": {"name": mine},
        "bbbb2222": {"name": theirs, "teams": {"bo": {"started": "x"}}, "seen": "2026-11-08"},
    }
    me, others = homes.press_names(homes.Branch(files, {"home": "aaaa1111"}), "aaaa1111", NOW)
    assert (me, list(others)) == (mine, [theirs])
    lifted = LIFTED.replace("beta-box", gatesweep.by_token(theirs))
    got = homes.press_offer(_check(lifted), me=me, held=(), others=others, today=TODAY)
    assert got == homes.PressOffer(False, theirs)


def test_the_newest_lifted_host_log_gate_is_the_one_looked_at():
    newer = '**Event (again):** it happens again.\ncheck: host-log witnessed kind press "apply x"\n\n**Fix:** f.'
    text = _check().replace("**Fix:** f.", newer)
    text += "- 2026-11-06: gate lifted: event (again) — by alpha; host-log passed; witnessed/w-2\n"
    assert _offer(text, held=("w-2",)) == homes.PressOffer()


def test_the_stage_pass_holds_off_a_check_whose_press_another_home_saw(tmp_path, monkeypatch):
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], capture_output=True, check=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "README.md").write_text("# Ledger\n")
    (tmp_path / "docs" / "ledger" / "TD-9.md").write_text(_check())
    git("add", "-A")
    git("commit", "-qm", "a check")
    branch = homes.Branch(
        {"a": {"name": "alpha"}, "b": {"name": "beta box", "teams": {"bo": {"started": "x"}}, "seen": "2026-11-08"}},
        {"home": "a"},
    )
    rows = [{"id": "TD-9", "kind": "live-check"}]
    monkeypatch.setattr(witness, "records", lambda: [])
    away, pressed = stage_tick._pressed_checks(tmp_path, "HEAD", rows, branch, "a", NOW)
    assert (away, pressed) == ({"TD-9"}, {"TD-9": "beta box"})
    assert stage_pass.new_targets({}, [{"id": "TD-9", "pickable": "yes"}], "ao", away) == []
    monkeypatch.setattr(witness, "records", lambda: [{"id": "w-1"}])
    assert stage_tick._pressed_checks(tmp_path, "HEAD", rows, branch, "b", NOW) == (frozenset(), {})


def test_a_check_offered_away_from_the_press_is_told_which_home_made_it(monkeypatch):
    launched: list = []

    def launch(org, team, doc, key, work, **where):
        launched.append(work)
        return SimpleNamespace()

    monkeypatch.setattr(stage_start, "launch", launch)
    monkeypatch.setattr(stage_start, "start", lambda *a, **k: None)
    reach = stage_pass.reach_for(None, None, None, {}, None, None, pressed_on={"TD-9": "beta box"})
    reach.start("build", stage_start.Work("TD-9"))
    reach.start("build", stage_start.Work("TD-8"))
    assert [w.pressed_on for w in launched] == ["beta box", ""]
