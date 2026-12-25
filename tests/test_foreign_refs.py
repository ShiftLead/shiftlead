"""TD-3998, design §4.10 *`ao msg` says where a bare reference looks to be another repo's*, and *The text's own repo*'s
pass-up stamp."""

from __future__ import annotations

import subprocess

import pytest

from sessionorc import hosts
from sessionorc.client import LocalClient
from shiftlead import cli


def _repo(tmp_path, name: str, *ids: int):
    root = tmp_path / name
    (root / "docs").mkdir(parents=True)
    body = "".join(f"## TD-{n:03}: an entry\n\n**Status:** Open\n\n" for n in ids)
    (root / "docs" / "technical_debt.md").write_text(f"# Debt\n\n{body}")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    return root


@pytest.fixture
def two_repos(tmp_path, monkeypatch):
    own, other = _repo(tmp_path, "own", 1), _repo(tmp_path, "other", 1, 2, 701)

    class Host:
        def repos(self):
            return [str(own), str(other)]

    monkeypatch.setattr(hosts, "local_host", lambda: Host())
    monkeypatch.chdir(own)
    return own, other


def _absent(ref: str) -> str:
    return f"{ref} is not on own's default branch or your checkout of it: if you mean another repo's, write other#{ref}"


@pytest.mark.unit
def test_an_entry_only_another_repo_holds_is_named(two_repos):
    assert cli.foreign_refs("own", ["TD-701 and TD-1, not TD-999"]) == [_absent("TD-701")]


@pytest.mark.unit
def test_words_naming_another_repo_are_read(two_repos):
    got = cli.foreign_refs("own", ["other TD-1 and other's #12"])
    assert got == ["TD-001 reads as own's: write other#TD-001", "#12 reads as own's: write other#12"]


@pytest.mark.unit
@pytest.mark.parametrize("between", ["PR", "pull request", "MR", "merge request", "entry"])
def test_a_word_for_the_thing_between_the_name_and_the_number_hides_nothing(two_repos, between):
    got = cli.foreign_refs("own", [f"other's {between} #12"])
    assert got == ["#12 reads as own's: write other#12"]


@pytest.mark.unit
def test_what_is_qualified_quoted_or_unjudged_is_left(two_repos):
    text = "other#TD-701, `TD-701`, a bare #12 and own TD-1\n```\nTD-701\n```"
    assert cli.foreign_refs("own", [text]) == []
    assert cli.foreign_refs("nowhere", ["TD-701"]) == []  # the home's checkout is not on this machine


@pytest.mark.unit
def test_an_entry_filed_in_the_senders_own_checkout_is_its_own(two_repos, tmp_path, monkeypatch):
    own, _ = two_repos
    tree = tmp_path / "own-wt"
    subprocess.run(["git", "-C", str(own), "worktree", "add", "-q", str(tree)], check=True)
    ledger = tree / "docs" / "technical_debt.md"
    ledger.write_text(ledger.read_text() + "## TD-701: filed here\n\n**Status:** Open\n")
    monkeypatch.chdir(tree)
    assert cli.foreign_refs("own", ["TD-701"]) == []


@pytest.mark.unit
def test_a_ledger_that_cannot_be_read_is_said(two_repos, capsys):
    own, _ = two_repos
    (own / "docs" / "technical_debt.md").unlink()
    cli._warn_foreign_refs("own", "TD-701")
    assert capsys.readouterr().err == "bare references were not checked: own's ledger cannot be read\n"


@pytest.mark.unit
def test_msg_says_it_after_the_send(two_repos, capsys, monkeypatch):
    def fake(method, **kw):
        entry = {"id": "m-1", "kind": "note", "repo": "own"}
        return {"entry": entry, "delivered": ["s2"], "entries": []}

    monkeypatch.setattr(cli, "call_sync", fake)
    monkeypatch.setattr(cli, "_addressee", lambda name: name)
    assert cli.main(["msg", "s2", "see TD-701", "--subject", "on TD-2"]) == 0
    got = capsys.readouterr()
    assert "→ s2" in got.out
    assert got.err.splitlines() == [_absent("TD-701"), _absent("TD-002")]


@pytest.mark.unit
def test_the_result_is_out_before_the_ledgers_are_read(two_repos, capsys, monkeypatch):
    seen = []
    entry = {"id": "m-1", "kind": "note", "repo": "own"}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: {"entry": entry, "delivered": ["s2"]})
    monkeypatch.setattr(cli, "_addressee", lambda name: name)
    monkeypatch.setattr(cli, "foreign_refs", lambda repo, texts: seen.append(capsys.readouterr().out) or [])
    assert cli.main(["msg", "s2", "see TD-701"]) == 0
    assert "→ s2" in seen[0]


@pytest.mark.unit
def test_a_pass_up_reads_its_question_by_the_passers_repo(two_repos, capsys, monkeypatch):
    got = {"id": "person", "msg": "m-1", "recommend": {"text": "keep it", "repo": "own"}}
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: got)
    up = ["msg", "--pass-up", "m-1", "--recommend", "keep it", "--question", "Keep TD-701?"]
    assert cli.main(up) == 0
    assert _absent("TD-701") in capsys.readouterr().err


@pytest.mark.integration
async def test_a_pass_to_the_person_stamps_the_passers_repo(agent, tmp_path, monkeypatch):
    async def repo_of(r):
        return "theirs" if r is not None and r.id.endswith("-tl") else "askers"

    monkeypatch.setattr(agent, "_record_repo", repo_of)
    shell = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "team": "t"}
    async with LocalClient() as person:
        ids = []
        for name in ("w", "tl"):
            (tmp_path / name).mkdir()
            ids.append((await person.call("create", **shell, name=name, dir=str(tmp_path / name)))["id"])
        w, tl = ids
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            got = await tc.call("pass_up", id=q, recommend="Keep it — the flag stays", question="Drop the flag?")
        assert got["recommend"]["repo"] == "theirs"
        (up,) = [e for e in agent.person_inbox if e.id == q]
        assert up.recommend["repo"] == "theirs" and up.repo == "askers"
        for sid in ids:
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_pass_to_the_director_stamps_the_passers_repo(agent, tmp_path, monkeypatch):
    async def repo_of(r):
        return "theirs" if r is not None and r.id.endswith("-tl") else "askers"

    monkeypatch.setattr(agent, "_record_repo", repo_of)
    shell = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "team": "t"}
    async with LocalClient() as person:
        ids = []
        for name in ("w", "tl", "dir"):
            (tmp_path / name).mkdir()
            ids.append((await person.call("create", **shell, name=name, dir=str(tmp_path / name)))["id"])
        w, tl, director = ids
        monkeypatch.setattr(agent, "_director_to_pass_to", lambda passer, asker: director)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            q = (await wc.call("msg", to=tl, text="rename the flag?", kind="ask"))["entry"]["id"]
            got = await tc.call("pass_up", id=q, recommend="Keep it — the flag stays")
        assert got["id"] == director and got["recommend"]["repo"] == "theirs"
        (up,) = [e for e in agent._graph()[director].inbox if e.id == q]
        assert up.recommend["repo"] == "theirs" and up.passes[-1]["recommend"]["repo"] == "theirs"
        for sid in ids:
            await person.call("kill", id=sid)
