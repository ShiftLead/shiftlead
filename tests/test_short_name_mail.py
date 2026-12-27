"""A question sent before the filing merge stays its entry's question, and every comparison of a mail's `about` with
an entry is by number (design §4.4 *A number the ledger does not hold yet*; TD-3604, the fifth review): the *waiting*
readers, rule 13's, a stage's and a member's open question, one open copy, a gone asker's live check, and an `about`
typed with its repo."""

from datetime import UTC, datetime

import pytest
from conftest import park_ticks
from test_moved_presses import entry, home, make, road, show
from test_short_name_ids import _checkout_session, _facts

from sessionorc import agent_common, entryid, stuck, work
from sessionorc.client import LocalClient
from sessionorc.models import MailEntry, ProgressEntry, Session, reference_of

NOW = datetime.now(UTC)
AT = NOW.isoformat()


@pytest.fixture(autouse=True)
def _known(monkeypatch):
    monkeypatch.setattr(entryid, "_REPO_PREFIXES", {"r": ("SL", "TD")})
    monkeypatch.setattr(entryid, "_REPO_IDS", {"r": ("SL-006",)})


def _ask(about: str, repo: str | None = "r", mid: str = "m-1", sid: str = "ao-w") -> MailEntry:
    return MailEntry(id=mid, from_=sid, to=["person"], at=AT, kind="ask", text="go?", about=about, repo=repo)


def _session(**kw) -> Session:
    return Session(id="ao-w", name="w", kind="agent", adapter="claude-code", dir="/x/r", repo="/x/r", **kw)


@pytest.mark.parametrize("about", ["TD-006", "td-6", "SL-006"])
def test_a_reference_of_a_mail_is_as_its_repos_ledger_spells_it(about):
    assert reference_of(about, "r") == "SL-006"
    assert work.waiting_of([_ask(about)])["ao-w"][0]["ref"] == "SL-006"


def test_a_reference_of_no_such_repo_or_no_id_stands():
    assert reference_of("TD-006", "plain") == "TD-006"
    assert reference_of("PR-12", "r") == "PR-012"
    assert reference_of("#7", "r") == "#7"
    assert entryid.as_held("TD-x", "r") == "TD-x"


@pytest.mark.parametrize("about", ["TD-006", "SL-006"])
@pytest.mark.parametrize("line", ["SL-006", "TD-6"])
def test_rule_13_reads_a_question_about_the_old_number(about, line):
    asked = stuck.asked_refs([_ask(about)], "/x/r", {"r": "/x/r"}, NOW)
    assert asked == {"SL-006"}
    assert stuck.asked_about({"entry": {"refs": [line]}}, asked, "r")


@pytest.mark.parametrize("about", ["TD-006", "SL-006"])
def test_a_holders_own_question_about_the_old_number_is_its_entrys(about):
    s = _session(outbox=[_ask(about)])
    assert stuck.own_question(s, "SL-006", None)
    assert agent_common.own_question(s, "SL-006") == (True, None)
    assert not stuck.own_question(s, "SL-007", None)
    assert agent_common.own_question(s, "SL-007") == (False, None)


async def test_an_asker_with_an_open_pull_request_still_waits_after_the_merge(agent):
    await park_ticks(agent)
    s = _session(progress=[ProgressEntry(ref="SL-006", status="claimed", source="declared", at=AT, pr=5)])
    s.host = agent.host
    agent.person_inbox = [_ask("TD-006")]
    assert [e.ref for e in agent._waiting_claims(s)] == ["SL-006"]


async def test_one_open_copy_holds_across_the_merge(agent):
    await park_ticks(agent)
    old, new = _ask("TD-006", mid="m-old"), _ask("SL-006", mid="m-new")
    agent.person_inbox = [old]
    with pytest.raises(Exception, match="m-old"):
        agent._check_one_open_copy({}, "ao-w", new)


async def test_a_gone_askers_live_check_is_found_by_the_old_number(agent, tmp_path):
    await park_ticks(agent)
    root = tmp_path / "r"
    agent._repos[str(root)] = _facts(root, "SL-006")
    agent._repos[str(root)]["ledger"]["entries"] = [{"id": "SL-006", "kind": "live-check"}]
    assert agent._live_check(str(root), "TD-006")


async def test_a_release_held_under_the_old_number_is_respelled(agent, tmp_path):
    await park_ticks(agent)
    s = _checkout_session(agent, tmp_path, "r", "SL-006")
    s.released = {"TD-006": {"at_drop": "a", "told": "a"}}
    try:
        assert agent._respell_claims(str(tmp_path / "r"))
        assert list(s.released) == ["SL-006"]
    finally:
        agent.sessions.pop(s.id)


@pytest.mark.parametrize("typed, stored", [("r#TD-6", "r#SL-006"), ("r#SL-6", "r#SL-006")])
async def test_an_about_typed_with_its_repo_is_stored_as_the_entry_is_spelled(agent, tmp_path, typed, stored):
    await park_ticks(agent)
    s = _checkout_session(agent, tmp_path, "r", "SL-006")
    try:
        got = await agent.rpc_msg(text="fyi", to="person", kind="note", about=typed, caller=s.id)
        assert got["entry"]["about"] == stored
        with pytest.raises(Exception, match="XY is no prefix of r"):
            await agent.rpc_msg(text="fyi again", to="person", kind="note", about="r#XY-6", caller=s.id)
    finally:
        agent.sessions.pop(s.id)


# -- Back to design on a short-name entry keeps its open pull request ---------------------------------------------

README = "# Ledger\n\nLedgerboard: 4\nPeople: paul\nPrefix: SL\n\n"


@pytest.mark.parametrize("branch", ["sl-190-x", "td-190-x"])
async def test_back_to_design_names_the_open_pull_request_of_a_short_name_entry(
    agent, tmp_path, forge, monkeypatch, branch
):
    text = entry(190).replace("TD-190", "SL-190")
    root = make(tmp_path, forge, {}, readme=README, files={"docs/ledger/SL-190.md": text})
    where = await home(agent, root, monkeypatch)
    agent._repos[where]["prs"] = {"open": [{"number": 77, "branch": branch}]}
    entryid.learn(agent._repos)
    async with LocalClient() as me:
        await road(me, where, "SL-190", "design", "rethink it")
    assert "open pull request #77" in show(root, "docs/ledger/SL-190.md")
