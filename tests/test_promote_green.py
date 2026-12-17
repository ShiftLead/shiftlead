"""TD-2405, design §6 *The newest green commit* and §4.7 `ao promote --green`: the home keeps `green.json`, the
newest commit of main its own precheck passed — from main's head read green, and from a run's verdict read once
the run ended on a commit main has moved past — derives the reading's `green` from it, and a person's press makes
that commit live as a forward promote: no hold, `kind` `promote`, a failure at main's head kept standing."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import test_promote
from conftest import park_ticks
from test_promote import _commit, _git, _merge, _register, _wait_gone

from sessionorc import promote
from sessionorc.client import AgentError, LocalClient

checkout = test_promote.checkout  # the fixture, shared
NOW = datetime.now(UTC)
GONE = 999999999  # a pid no process holds: a run that ended


def _checks(monkeypatch, by_sha: dict[str, tuple], default=("pending", "", None, "pending")) -> list:
    """`read_checks` answering by commit; each call recorded as `(sha, keep, rule)`."""
    calls = []

    def read(root, sha, keep=True, rule=False):
        calls.append((sha, keep, rule))
        return by_sha.get(sha, default)

    monkeypatch.setattr(promote, "read_checks", read)
    return calls


def _ended(sha: str, at: datetime | None = None, **kw) -> None:
    """`precheck.json` for a run of the home's on `sha` that has ended."""
    f = {"sha": sha, "at": (at or NOW).isoformat(), "pid": GONE, "started": None, "log": "x", **kw}
    promote._write(promote.repo_dir("repo") / "precheck.json", f)


def _reading(main: str, live: str, pending: list[str], **kw) -> dict:
    return {
        "main": main, "live": live, "live_why": None, "tree": "elsewhere", "precheck": "pending",
        "checks": "pending", "pending": [{"sha": s, "subject": f"s-{s[:4]}"} for s in pending], **kw,
    }  # fmt: skip


SUCCESS = ("green", "", None, "success")


# -- what is kept ------------------------------------------------------------------------------------------


def test_a_non_head_runs_verdict_is_read_once_and_keeps_green(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    calls = _checks(monkeypatch, {b: SUCCESS})
    _ended(b, exit=0)
    r = _reading(c, first, [c, b])
    promote.precheck_on_main(checkout, "repo", r, NOW)
    assert calls == [(b, False, True)]  # the precheck rule read, main's kept state left alone
    assert promote.precheck_run("repo")["verdict"] == "green"
    assert promote.read_green("repo") == {"sha": b, "at": NOW.isoformat()}
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=5))
    assert calls == [(b, False, True)]  # read once per run: the `verdict` field
    assert promote.read_green("repo")["at"] == NOW.isoformat()


def test_a_run_that_ended_while_mains_head_carried_a_status_is_read(checkout, monkeypatch):
    """The read is made ahead of `precheck_on_main`'s returns on a head that already carries a status."""
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    for pre in ("failure", "success", "pending"):
        promote.clear("repo", "green")
        _checks(monkeypatch, {b: SUCCESS})
        _ended(b, exit=0)
        promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b], precheck=pre), NOW)
        assert promote.read_green("repo")["sha"] == b, pre


def test_a_passed_precheck_beside_a_pending_check_counts_and_a_failed_fold_does_not(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: ("pending", "", None, "success")})
    _ended(b, exit=0)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW)
    assert promote.read_green("repo")["sha"] == b and promote.precheck_run("repo")["verdict"] == "pending"
    promote.clear("repo", "green")
    _checks(monkeypatch, {b: ("failed", "", None, "success")})
    _ended(b, exit=0)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW)
    assert promote.read_green("repo") is None and promote.precheck_run("repo")["verdict"] == "failed"


@pytest.mark.parametrize("exit_", [0, None])
def test_an_absent_read_after_an_exit_0_or_unknown_run_is_retried_then_written_after_an_hour(
    checkout, monkeypatch, exit_
):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    calls = _checks(monkeypatch, {b: ("unknown", "no cadence/precheck", None, "absent")})
    _ended(b, at=NOW, exit=exit_)
    for minutes in (1, 30):
        promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=minutes))
        assert "verdict" not in promote.precheck_run("repo")
    assert len(calls) == 2  # one read a pass
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=61))
    assert promote.precheck_run("repo")["verdict"] == "absent" and promote.read_green("repo") is None
    # and a status that shows within the hour is read green
    _checks(monkeypatch, {b: ("unknown", "x", None, "absent")})
    _ended(b, at=NOW, exit=exit_)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=1))
    _checks(monkeypatch, {b: SUCCESS})
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=2))
    assert promote.read_green("repo")["sha"] == b


def test_an_absent_read_after_a_failed_exit_and_an_unread_one_past_the_hour(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: ("unknown", "x", None, "absent")})
    _ended(b, exit=1)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW)
    assert promote.precheck_run("repo")["verdict"] == "absent"  # read once: a failed run never shows green
    _checks(monkeypatch, {b: ("unknown", "HTTP 502", None, "unread")})
    _ended(b, at=NOW, exit=0)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=5))
    assert "verdict" not in promote.precheck_run("repo")  # a read never made writes none
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b]), NOW + timedelta(minutes=61))
    assert promote.precheck_run("repo")["verdict"] == "unread"


def test_mains_green_head_keeps_green_and_marks_its_run_read(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    _ended(b, exit=0)
    r = _reading(b, first, [b], checks="green", precheck="success")
    promote.green_head(checkout, "repo", r, NOW)
    assert promote.read_green("repo")["sha"] == b and promote.precheck_run("repo")["verdict"] == "green"
    calls = _checks(monkeypatch, {})
    c = _merge(checkout, "c")
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b], precheck="success"), NOW)
    assert calls == []  # its verdict was written while it was main's head: not read again


def test_green_is_never_moved_back_to_an_ancestor(checkout):
    a = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    promote.keep_green(checkout, "repo", b, NOW)
    promote.keep_green(checkout, "repo", a, NOW + timedelta(minutes=1))
    assert promote.read_green("repo") == {"sha": b, "at": NOW.isoformat()}
    promote.keep_green(checkout, "repo", b, NOW + timedelta(minutes=2))
    assert promote.read_green("repo")["at"] == NOW.isoformat()  # the same commit: `at` the first green read
    c = _merge(checkout, "c")
    promote.keep_green(checkout, "repo", c, NOW + timedelta(minutes=3))
    assert promote.read_green("repo")["sha"] == c
    _git(checkout, "checkout", "-q", "--detach", a)
    d = _commit(checkout, "d")  # neither side of `c`: main's history rewritten
    promote.keep_green(checkout, "repo", d, NOW + timedelta(minutes=4))
    assert promote.read_green("repo")["sha"] == d


def test_no_green_json_in_a_repo_without_precheck(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: SUCCESS})
    _ended(b, exit=0)
    promote.precheck_on_main(checkout, "repo", _reading(c, first, [c, b], precheck=None), NOW)
    promote.green_head(checkout, "repo", _reading(c, first, [c, b], precheck=None, checks="green"), NOW)
    assert promote.read_green("repo") is None
    # and the pass, whose checks fixture reads no precheck, keeps none
    monkeypatch.setattr(promote, "read_checks", lambda root, sha, keep=True, rule=False: ("green", "", None, None))
    promote.survey([str(checkout)], {}, True, {}, NOW)
    assert promote.read_green("repo") is None


# -- the reading -------------------------------------------------------------------------------------------


def test_the_readings_green_and_when_it_is_none():
    m, g, x, live = "m" * 40, "g" * 40, "x" * 40, "l" * 40
    kept = {"sha": g, "at": "t"}
    assert promote.green_of(_reading(m, live, [m, x, g]), kept) == {
        "sha": g,
        "subject": "s-gggg",
        "at": "t",
        "behind": 2,
    }
    # green while main's head is prechecking: the very wait it answers
    r = _reading(m, live, [m, g], checks="pending", checks_why=f"prechecking {m[:7]}", prechecking=m)
    assert promote.green_of(r, kept)["behind"] == 1
    # a failure standing does not clear it
    assert promote.green_of(_reading(m, live, [m, g], failed={"sha": m, "blocks": m}), kept)
    for why, r, k in [
        ("the head is green", _reading(m, live, [m, g], checks="green"), kept),
        ("nothing is green", _reading(m, live, [m, g]), None),
        ("live is at or past it", _reading(m, g, [m]), kept),
        ("the head itself", _reading(m, live, [m]), {"sha": m, "at": "t"}),
        ("a run in flight", _reading(m, live, [m, g], inflight={"sha": m}), kept),
        ("a hold", _reading(m, live, [m, g], held={"sha": live}), kept),
        ("live unread", _reading(m, live, [m, g], live_why="down"), kept),
        ("main unread", _reading(None, live, [g]), kept),
        ("pending cut before it", {**_reading(m, live, [m, x]), "pending_more": 1}, kept),
        ("no pending", {**_reading(m, live, []), "pending": None}, kept),
    ]:
        assert promote.green_of(r, k) is None, why


def test_the_pass_derives_green_while_mains_head_is_prechecking(checkout, monkeypatch):
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: SUCCESS})
    _ended(b, exit=0)
    readings, *_ = promote.survey([str(checkout)], {}, True, {}, NOW)
    g = readings["repo"]["green"]
    assert (g["sha"], g["subject"], g["behind"]) == (b, "b", 1)
    assert readings["repo"]["main"] == c and readings["repo"]["live"] == first


# -- the press ---------------------------------------------------------------------------------------------


def _blocked(checkout: Path) -> Path:
    """The fixture's block with a gate: while `gate` exists, `run` waits, so the run stays in flight."""
    live = checkout.parent / "live"
    gate = checkout.parent / "gate"
    (checkout / ".shiftlead.yml").write_text(
        f"promote:\n  run: while [ -e {gate} ]; do sleep 0.05; done; git rev-parse HEAD > {live}\n  check: cat {live}\n"
    )
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "block")
    _git(checkout, "push", "-q", "origin", "main")
    (checkout.parent / "live").write_text(_git(checkout, "rev-parse", "HEAD") + "\n")
    return gate


async def _settle(agent) -> None:
    _wait_gone(agent._promotes["repo"]["inflight"]["pid"])
    agent._promote_watch_at = float("-inf")
    await agent._refresh_promotes()


async def test_green_press_makes_the_green_commit_live_with_no_hold_and_auto_takes_the_head_on(
    agent, checkout, monkeypatch
):
    """The entry's *Done when*: main's head still prechecking, an older commit of `live..main` passed the home's
    precheck — `ao promote status` names it, `--green` makes it live with no `held.json`, and a later green head
    is promoted by `auto`."""
    from shiftlead import cli

    await park_ticks(agent)
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    _register(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    checks = {b: SUCCESS, c: ("pending", "", None, "pending")}
    _checks(monkeypatch, checks)
    _ended(b, exit=0)
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    r = agent._promotes["repo"]
    assert r["green"]["sha"] == b and r["green"]["behind"] == 1
    line = cli._promote_line("repo", r)
    assert f"· passed precheck: {b[:7]} " in line and ", 1 behind main" in line
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", green=True)  # `ao promote --green` sends no sha
        assert (got["sha"], got["kind"], got["green"], got["behind"], got["from"]) == (b, "promote", True, 1, first)
        assert got["checks"] == "green"
        f = agent._promotes["repo"]["inflight"]
        assert (f["kind"], f["green"], f["by"], f["ahead"], f["from"]) == ("promote", True, "person", 1, first)
        assert agent._promotes["repo"]["green"] is None  # every start sets it to None
        await _settle(agent)
    r = agent._promotes["repo"]
    assert r["live"] == b and r["inflight"] is None and promote.held("repo") is None and r["held"] is None
    assert promote.last("repo")["kind"] == "promote" and promote.last("repo")["done"]
    notes = [e.text for e in agent.person_inbox if e.from_ == "system"]
    assert notes[-1] == f"promoted `repo` `{b[:7]}` — 1 commit · main is 1 ahead"
    monkeypatch.setattr(type(agent), "_promote_auto", staticmethod(lambda: {"repo": True}))
    checks[c] = SUCCESS
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    assert agent._promotes["repo"]["inflight"]["sha"] == c and agent._promotes["repo"]["inflight"]["by"] == "auto"
    await _settle(agent)
    assert agent._promotes["repo"]["live"] == c


async def test_green_press_refusals_in_their_words(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    gate = _blocked(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    checks = {b: ("pending", "", None, "pending"), c: ("pending", "", None, "pending")}
    _checks(monkeypatch, checks)
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="promote takes --sha or --back, not both"):
            await person.call("promote", repo="repo", green=True, back=True)
        with pytest.raises(AgentError, match="no commit of main ahead of live has passed its precheck"):
            await person.call("promote", repo="repo", green=True)
        with pytest.raises(AgentError, match=f"checks on {b[:7]} are pending"):
            await person.call("promote", repo="repo", green=True, sha=b)
        with pytest.raises(AgentError, match=f"{first[:7]} is not ahead of live"):
            await person.call("promote", repo="repo", green=True, sha=first)
        checks[c] = SUCCESS
        with pytest.raises(AgentError, match="main's head is green — ao promote"):
            await person.call("promote", repo="repo", green=True)
        checks[c] = ("pending", "", None, "pending")
        (checkout.parent / "live").write_text("not a commit\n")
        with pytest.raises(AgentError, match="--green refused — live unknown — check did not print one full commit"):
            await person.call("promote", repo="repo", green=True, sha=b)
        (checkout.parent / "live").write_text(first + "\n")
        # (3): a run in flight
        gate.write_text("")
        try:
            await person.call("promote", repo="repo")
            with pytest.raises(AgentError, match="in flight.*precondition: inflight"):
                await person.call("promote", repo="repo", green=True, sha=b)
        finally:
            gate.unlink()
        await _settle(agent)
        assert agent._promotes["repo"]["live"] == c


async def test_the_holds_refusal_with_and_without_a_sha(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: SUCCESS})
    promote._write(promote.repo_dir("repo") / "green.json", {"sha": b, "at": NOW.isoformat()})
    promote._write(promote.repo_dir("repo") / "held.json", {"sha": first, "from": c, "main": c, "at": "t"})
    async with LocalClient() as person:
        for how in ({}, {"sha": b}):
            with pytest.raises(AgentError) as e:
                await person.call("promote", repo="repo", green=True, **how)
            assert (
                f"live was rolled back to {first[:7]}: promote main's head, which ends the hold, or roll back "
                in str(e.value)
            ), how
    assert agent._promotes["repo"]["green"] is None  # the reading carries none under a hold
    assert promote.inflight("repo") is None


async def test_a_sha_at_mains_head_takes_the_plain_press(agent, checkout, monkeypatch):
    await park_ticks(agent)
    _register(checkout)
    c = _merge(checkout, "c")
    _checks(monkeypatch, {})
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", green=True, sha=c)
        assert got["sha"] == c and "green" not in got and "green" not in agent._promotes["repo"]["inflight"]
        await _settle(agent)


async def test_a_green_start_keeps_a_failure_at_mains_head_and_a_failed_green_run_leaves_it(
    agent, checkout, monkeypatch
):
    await park_ticks(agent)
    _register(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    # from here on the block's run fails, leaving live where it was
    (checkout / ".shiftlead.yml").write_text(f"promote:\n  run: exit 3\n  check: cat {checkout.parent / 'live'}\n")
    b = _merge(checkout, "b")
    c = _merge(checkout, "c")
    _checks(monkeypatch, {b: SUCCESS})
    promote._write(promote.repo_dir("repo") / "green.json", {"sha": b, "at": NOW.isoformat()})
    at_head = {"sha": c, "at": "t", "why": "it broke", "blocks": c, "log": None}
    promote._write(promote.repo_dir("repo") / "failed.json", at_head)
    async with LocalClient() as person:
        got = await person.call("promote", repo="repo", green=True)
        assert got["sha"] == b
        assert promote.failed("repo") == at_head  # kept by the green start
        assert agent._promotes["repo"]["failed"]["blocks"] == c
        await _settle(agent)  # the pass beside the intent keeps it too
    r = agent._promotes["repo"]
    assert r["live"] == first and r["inflight"] is None
    assert promote.failed("repo") == at_head and r["failed"]["blocks"] == c
    notes = [e.text for e in agent.person_inbox if e.from_ == "system"]
    assert notes[-1].startswith(f"promote of `repo` `{b[:7]}` failed — ")  # told by its note alone


def test_a_green_run_failing_with_no_failure_standing_blocks_its_own_commit(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    g = "g" * 40
    out = promote.fail("r", {"sha": g, "kind": "promote", "green": True, "by": "person"}, "boom")
    assert promote.failed("r") == out and out["blocks"] == g
    # a failure at its own commit is replaced as any is
    out = promote.fail("r", {"sha": g, "kind": "promote", "green": True, "by": "person"}, "again")
    assert promote.failed("r")["why"] == "again"


async def test_green_is_none_after_every_start(agent, checkout, monkeypatch):
    """A press's, a rollback's, a green press's and `auto`'s start each leave the reading's `green` None."""
    await park_ticks(agent)
    monkeypatch.setattr(promote, "PROMOTE_SETTLE", 0.0)
    _register(checkout)
    gate = _blocked(checkout)
    first = _git(checkout, "rev-parse", "HEAD")
    b = _merge(checkout, "b")
    _merge(checkout, "c")
    _checks(monkeypatch, {b: SUCCESS})

    def keep() -> None:
        promote._write(promote.repo_dir("repo") / "green.json", {"sha": b, "at": NOW.isoformat()})

    async with LocalClient() as person:
        for how in ({}, {"sha": first[:9]}, {"green": True}):
            keep()
            (checkout.parent / "live").write_text(first + "\n")
            gate.write_text("")
            try:
                await person.call("promote", repo="repo", **how)
                assert agent._promotes["repo"]["green"] is None, how
                agent._promote_watch_at = float("-inf")
                await agent._refresh_promotes()
                assert agent._promotes["repo"]["green"] is None, how
            finally:
                gate.unlink()
            await _settle(agent)
            promote.clear("repo", "held")
    keep()
    (checkout.parent / "live").write_text(first + "\n")
    monkeypatch.setattr(type(agent), "_promote_auto", staticmethod(lambda: {"repo": True}))
    _checks(monkeypatch, {b: SUCCESS}, default=SUCCESS)  # the head green: `auto` starts
    promote.clear("repo", "green")
    agent._promote_read_at = float("-inf")
    await agent._refresh_promotes()
    assert agent._promotes["repo"]["inflight"]["by"] == "auto" and agent._promotes["repo"]["green"] is None
    await _settle(agent)


def test_the_note_of_a_green_promote():
    g = "g" * 40
    intent = {"sha": g, "from": "l" * 40, "ahead": 2, "kind": "promote", "green": True}
    assert promote.note_text("r", intent, 3) == "promoted `r` `ggggggg` — 2 commits · main is 3 ahead"
    assert promote.note_text("r", intent, 0) == "promoted `r` `ggggggg` — 2 commits"
    assert promote.note_text("r", intent, None) == "promoted `r` `ggggggg` — 2 commits"
    assert promote.note_text("r", {**intent, "green": False}, 3) == "promoted `r` `ggggggg` — 2 commits"


# -- the CLI -----------------------------------------------------------------------------------------------


def test_ao_promote_green_sends_green_and_prints_what_it_promotes(monkeypatch, capsys):
    from shiftlead import cli

    sent = []
    got = {
        "repo": "shiftlead", "sha": "b" * 40, "kind": "promote", "from": "a" * 40, "started": "t", "log": "/l",
        "checks": "pending", "checks_why": None, "green": True, "behind": 2,
    }  # fmt: skip
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: sent.append((m, p)) or got)
    assert cli.main(["promote", "shiftlead", "--green"]) == 0
    assert sent == [("promote", {"repo": "shiftlead", "green": True})]
    out = capsys.readouterr().out
    assert out.startswith("promoting shiftlead bbbbbbb, 2 behind main — log: /l")
    assert "checks on bbbbbbb read pending" in out
    for other in (["--sha", "abcdef1"], ["--back"]):
        assert cli.main(["promote", "shiftlead", "--green", *other]) != 0
        assert "one of --sha, --back and --green" in capsys.readouterr().err
    assert len(sent) == 1


def test_ao_promote_status_names_the_green_commit(monkeypatch, capsys):
    from shiftlead import cli

    at = (datetime.now(UTC) - timedelta(minutes=12)).isoformat()
    reading = {
        "live": "4" * 40, "main": "9" * 40, "ahead": 3, "checks": "pending", "auto": True,
        "green": {"sha": "7" * 40, "subject": "x", "at": at, "behind": 1},
    }  # fmt: skip
    monkeypatch.setattr(cli, "call_sync", lambda m, **p: {"home": "kmaster", "promotes": {"shiftlead": reading}})
    assert cli.main(["promote", "status"]) == 0
    out = capsys.readouterr().out
    assert "checks pending · passed precheck: 7777777 12m, 1 behind main · auto on" in out
    reading["green"] = None
    cli.main(["promote", "status"])
    assert "passed precheck" not in capsys.readouterr().out


def test_green_json_is_read_as_written(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    assert promote.read_green("r") is None
    (promote.repo_dir("r")).mkdir(parents=True)
    (promote.repo_dir("r") / "green.json").write_text(json.dumps({"sha": "a" * 40, "at": "t"}))
    assert promote.read_green("r") == {"sha": "a" * 40, "at": "t"}
