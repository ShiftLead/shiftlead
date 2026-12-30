"""A sync pull request another home's session holds is not merged under it (design §6 *Sync*, §4.4c *A claim no team
made*, TD-4460): the running agent, whose checkout is one home's of two on a bare origin. The check, the gate and every
`gh` call are stubbed, as in `test_sync_pass`."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_claims_across_homes import apart, live, pushed, step  # noqa: F401 — the fixture
from test_homes import two  # noqa: F401 — the fixture
from test_stagerecord import repo  # noqa: F401 — the fixture `two` takes
from test_sync_pass import HEAD, _names, _pr, agent, gh  # noqa: F401 — the fixtures

from sessionorc import hosts, mail
from shiftlead.stagerecord import StageStore

BRANCH = "cadence-sync-2026-10-15"

pytestmark = pytest.mark.integration
# ruff: noqa: F811 — the fixtures, imported and then taken by name


@pytest.fixture
def homes_of(two, agent, gh, monkeypatch):
    """`(root, other)`: the agent's checkout with its green sync PR, and the second home."""
    a, b = two
    root = str(a.root)
    local = SimpleNamespace(name=hosts.local_host().name, repos=lambda: [root])
    monkeypatch.setattr(hosts, "local_host", lambda: local)
    agent._repos[root] = {"name": a.root.name, "remote": "git@github.com:o/repo.git", "prs": {"open": [_pr()]}}
    return root, b


def _holding(other, how: str) -> None:
    """A live session of the second home: on the PR's branch, or claiming its number."""
    now = datetime.now(UTC)
    if how == "branch":
        pushed(other, BRANCH)
        step(other, [live("s1", BRANCH, at=now)], at=now)
    else:
        step(other, [live("s1", "main", "pr:1097", at=now)], at=now)


@pytest.mark.parametrize("how", ["branch", "claim"])
@pytest.mark.parametrize("stepped", [False, True], ids=["no-homes-step-yet", "stepped"])
async def test_a_sync_pr_another_homes_session_holds_is_merged_only_once_that_lapses(
    agent,
    gh,
    homes_of,
    monkeypatch,
    how,
    stepped,
):
    root, other = homes_of
    _holding(other, how)
    if stepped:
        StageStore(root).ask()  # the held tip is minutes old by then
        await agent._homes_step(root)
    await agent._sync_pass()
    assert "merge" not in _names(gh)
    assert agent._repos[root].get("sync", {}).get("1097", {}).get("verdict", "") == ""
    if stepped:
        assert "gate" not in _names(gh), "held at the take-up: not judged at all"
    monkeypatch.setattr(mail, "LEASE_TTL", timedelta(0))
    await agent._sync_pass()
    assert agent._repos[root]["sync"]["1097"]["verdict"] == "merged"


async def test_where_the_other_homes_cannot_be_read_before_the_merge_nothing_is_merged_and_no_try_counted(
    agent,
    gh,
    homes_of,
    monkeypatch,
):
    root, _other = homes_of

    async def unread(_root):
        return False

    monkeypatch.setattr(agent, "_homes_look", unread)
    await agent._sync_pass()
    entry = agent._repos[root]["sync"]["1097"]
    assert "merge" not in _names(gh) and entry["verdict"] == "" and not entry.get("tries")


async def test_a_lifts_pr_another_homes_session_holds_is_in_somebodys_hands(agent, homes_of, monkeypatch):
    root, other = homes_of
    _holding(other, "branch")
    monkeypatch.setattr(agent, "_sync_jobs", _no_jobs)
    assert await agent._lift_hands(root, _pr(head=HEAD)) is True


async def _no_jobs(_root):
    return frozenset()
