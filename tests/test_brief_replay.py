"""TD-217 slice 2, design §6 *A replay fills the brief again*: a replay fills the brief
again from what it was made from (`prompt_from`), a file in a checkout read as merged
(`origin/<default>:<path>`) and never from the working tree; a file that cannot be read, or no
`prompt_from`, replays the stored prompt and the `restarts` entry says `prompt: stored`. The record
carries `brief: {at, sources: [{path, sha}]}` from each create."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import brief, paths
from sessionorc.client import LocalClient


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "docs").mkdir(parents=True)
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    return r


def _merge(repo: Path, text: str) -> None:
    """A commit of the supplement, then `origin/main` moved to it: what a merged PR and a fetch leave."""
    (repo / "docs" / "b.md").write_text(text)
    _git(repo, "add", "docs/b.md")
    _git(repo, "commit", "-q", "-m", "brief")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def _made_from(tmp_path: Path, repo: Path) -> dict:
    base = tmp_path / "grinder.md"  # the installed template: outside any checkout, read from disk
    base.write_text("base: {repo} / lane {lane}\n")
    return {
        "base": str(base),
        "slots": {"{repo}": {"file": str(repo / "docs" / "b.md")}, "{lane}": {"text": "TD-1"}},
        "prefix": "P\n",
    }


@pytest.mark.unit
def test_fill_reads_a_checkouts_file_as_merged_and_the_rest_from_disk(tmp_path):
    repo = _repo(tmp_path)
    _merge(repo, "merged {lane}\n")
    (repo / "docs" / "b.md").write_text("an unmerged edit\n")  # the working tree is never a running brief
    made = _made_from(tmp_path, repo)
    text, sources = brief.fill(made)
    assert text == "P\nbase: merged TD-1 / lane TD-1\n"
    assert [s["path"] for s in sources] == [made["base"], str(repo / "docs" / "b.md")]
    assert sources[1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")  # git's own blob id
    assert sources[0]["sha"] == _git(tmp_path, "hash-object", str(tmp_path / "grinder.md"))
    # a client's create reads what it read: the working tree
    assert brief.fill(made, merged=False)[0] == "P\nbase: an unmerged edit / lane TD-1\n"
    # an empty supplement is the `none` word, as the client fills it
    _merge(repo, "  \n")
    assert brief.fill(made)[0] == "P\nbase: none / lane TD-1\n"
    assert brief.record(made)["sources"][1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")


@pytest.mark.unit
def test_what_cannot_be_read_is_said_and_never_guessed(tmp_path):
    repo = _repo(tmp_path)
    _merge(repo, "x\n")
    (repo / "docs" / "new.md").write_text("only here\n")  # in the checkout, never merged
    made = _made_from(tmp_path, repo)
    made["slots"]["{repo}"] = {"file": str(repo / "docs" / "new.md")}
    with pytest.raises(brief.Unreadable, match="docs/new.md is not on origin/"):
        brief.fill(made)
    with pytest.raises(brief.Unreadable):
        brief.fill({**made, "base": str(tmp_path / "gone.md")})
    with pytest.raises(brief.Unreadable, match="no base"):
        brief.fill({"slots": {}})
    assert brief.record({**made, "base": str(tmp_path / "gone.md")}) is None


@pytest.mark.unit
def test_a_brief_under_the_homes_work_tree_is_read_from_disk_whatever_its_remote(tmp_path, monkeypatch):
    """§4.9: the home is a work tree of its three definition files, not a checkout a brief is merged
    into — with a remote named `origin` added there, a brief kept under it still reads (the techlead's
    read of #800)."""
    home = tmp_path / "home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    home.mkdir()
    _git(home, "init", "-q", "-b", "main")
    _git(home, "config", "user.email", "t@example.com")
    _git(home, "config", "user.name", "t")
    (home / "org.yml").write_text("teams: {}\n")
    _git(home, "add", "org.yml")
    _git(home, "commit", "-q", "-m", "defs")
    _git(home, "update-ref", "refs/remotes/origin/main", "HEAD")  # the person's own remote, fetched
    (home / "briefs").mkdir()
    (home / "briefs" / "mine.md").write_text("my own brief\n")  # untracked, as every brief there is
    assert brief.read(str(home / "briefs" / "mine.md"))[0] == "my own brief\n"
    # a checkout that is not the home still refuses what is not merged
    repo = _repo(tmp_path)
    _merge(repo, "x\n")
    (repo / "docs" / "new.md").write_text("only here\n")
    with pytest.raises(brief.Unreadable, match="not on origin/"):
        brief.read(str(repo / "docs" / "new.md"))


def _crash(agent, sid: str) -> None:
    rec = agent.sessions[sid]
    rec.state, rec.pane, rec.exit_code = "exited", True, 1
    agent.store.save(rec)


async def _replayed(agent, sid: str) -> None:
    """The home's replay of an ended run from its launch record, as rule 3's fill and a lost brief make it: no
    rule's own test of whom it acts on stands between."""
    _crash(agent, sid)
    await agent._replay(agent.sessions[sid], "lost-brief", keep_mail=True)


def _launched(sid: str) -> str:
    return json.loads((paths.launch_dir() / f"{sid}.json").read_text())["prompt"]


@pytest.mark.integration
async def test_a_replay_hands_the_merged_brief_and_the_record_names_what_it_read(agent, tmp_path):
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "first {lane}\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(work),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="P\nbase: first TD-1 / lane TD-1\n",
                prompt_from=made,
            )
        )["id"]
        first = agent.sessions[sid].brief
        assert first and [s["path"] for s in first["sources"]] == [made["base"], str(repo / "docs" / "b.md")]

        _merge(repo, "second {lane}\n")  # a merged change to the supplement
        (repo / "docs" / "b.md").write_text("a branch's edit\n")  # and an unmerged one on top
        await _replayed(agent, sid)
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["lost-brief"] and "prompt" not in new.restarts[0]
        assert _launched(sid) == "P\nbase: second TD-1 / lane TD-1\n"  # what `create` was handed
        assert new.brief["sources"][1]["sha"] == _git(repo, "rev-parse", "origin/main:docs/b.md")
        assert new.brief["sources"][1]["sha"] != first["sources"][1]["sha"]

        # a file that cannot be read now: the stored prompt, and the entry says so
        Path(made["base"]).unlink()
        await _replayed(agent, sid)
        again = agent.sessions[sid]
        assert [r["why"] for r in again.restarts] == ["lost-brief", "lost-brief"] and again.restarts[1][
            "prompt"
        ] == "stored"
        assert again.brief is None  # what the create would record is not what the prompt was made from
        assert _launched(sid) == "P\nbase: second TD-1 / lane TD-1\n"
        await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_prompt_typed_whole_replays_as_stored(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(tmp_path),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                supervised=True,
                prompt="just this",
            )
        )["id"]
        assert agent.sessions[sid].brief is None
        await _replayed(agent, sid)
        new = agent.sessions[sid]
        assert new.restarts[0]["prompt"] == "stored" and _launched(sid) == "just this"
        await person.call("kill", id=sid)


async def test_a_member_on_a_node_replays_its_stored_prompt(agent, tmp_path):
    """The techlead's read of #745: a member on a node replays as stored — its `prompt_from` names
    files on that host, and the home reads its own disk — even when the home could read a file of
    that path; the `restarts` entry says `prompt: stored`."""
    from types import SimpleNamespace

    repo = _repo(tmp_path)
    _merge(repo, "merged\n")
    made = _made_from(tmp_path, repo)
    params = {"prompt": "as handed", "prompt_from": made}
    entry: dict = {}
    node = SimpleNamespace(id="ao-w", host=f"{agent.host}-node")
    assert await agent._refill_prompt(node, params, entry) is None
    assert entry == {"prompt": "stored"} and params["prompt"] == "as handed"
    # the same launch record on the home refills from the merged file
    entry = {}
    here = SimpleNamespace(id="ao-w", host=agent.host)
    assert (await agent._refill_prompt(here, params, entry))["sources"]
    assert entry == {} and params["prompt"] == "P\nbase: merged / lane TD-1\n"


@pytest.mark.integration
async def test_a_scheduled_start_keeps_prompt_from_and_fills_it_at_the_instant(agent, tmp_path):
    """The techlead's note on #714: a create with `start_at` keeps `prompt_from` through
    `launch_params`, and the start — a replay — reads the files as they are then."""
    await park_ticks(agent)
    repo = _repo(tmp_path)
    _merge(repo, "then {lane}\n")
    made = _made_from(tmp_path, repo)
    work = tmp_path / "work"
    work.mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name="w",
                dir=str(work),
                adapter="shell",
                argv=["bash", "--norc", "--noprofile"],
                unattended=True,
                prompt="P\nbase: then TD-1 / lane TD-1\n",
                prompt_from=made,
                start_at=(datetime.now(UTC) + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
            )
        )["id"]
        assert agent._read_launch(sid)["prompt_from"] == made
        _merge(repo, "now {lane}\n")
        await person.call("set_start", id=sid, start_at="now")
        await agent._keep_running(datetime.now(UTC) + timedelta(seconds=1))
        new = agent.sessions[sid]
        assert [r["why"] for r in new.restarts] == ["start"] and "prompt" not in new.restarts[0]
        assert _launched(sid) == "P\nbase: now TD-1 / lane TD-1\n"
        await person.call("kill", id=sid)


@pytest.mark.unit
def test_a_crlf_file_fills_as_the_client_reads_it(tmp_path):
    """The review of #745: the client reads with universal newlines, so the replay does too."""
    base = tmp_path / "b.md"
    base.write_bytes(b"one\r\ntwo {x}\r\n")
    assert brief.fill({"base": str(base), "slots": {"{x}": {"text": "X"}}})[0] == "one\ntwo X\n"


@pytest.mark.unit
def test_a_template_record_from_before_a_slot_existed_reads_the_file_beside_its_base(tmp_path):
    # design §6 *A replay fills the brief again*; the first shape's item 5 (§4.9c *What this replaces*): a record whose
    # slots predate `{stage}` and `{flow}` is told what it was told before — `<stem>.stage.md` beside the template,
    # `none` where there is no such file
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | {stage} | {flow} | {lane}\n")
    (tmp_path / "grinder.stage.md").write_text("held words for {lane}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo {stage}\n")  # a brace word in a slot's text is never the default pass's
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{lane}": {"text": "TD-1"}}}
    text, sources = brief.fill(made)
    assert text == "base: repo {stage} | held words for TD-1 | none | TD-1\n"
    assert [s["path"] for s in sources] == [str(base), str(tmp_path / "grinder.stage.md"), str(sup)]
    # a slot the record names is filled from it, never from the file beside
    made["slots"]["{stage}"] = {"text": "S"}
    sup.write_text("repo\n")  # (a later slot still replaces its name in an earlier one's text: named, not this pass's)
    assert brief.fill(made)[0] == "base: repo | S | none | TD-1\n"
    # a base no template made (its slots never name `{repo}`) is left as it is
    whole = {"base": str(base), "slots": {"{lane}": {"text": "TD-1"}}}
    assert brief.fill(whole)[0] == "base: {repo} | {stage} | {flow} | TD-1\n"


@pytest.mark.unit
def test_a_record_from_before_the_layout_slots_replays_its_stored_prompt(tmp_path):
    """TD-588, design §4.9c: a repo's layout cannot come from a file beside the package's template, so
    a record whose slots predate `{test}`, `{gate}` … — in its base or in a file slot's text — is
    `Unreadable` and replays the prompt it started with; one that names them fills them as recorded."""
    from shiftlead import repoconfig

    assert brief.LAYOUT_SLOTS == repoconfig.LAYOUT_SLOTS  # the two packages name the same slots
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | run {test} | gate {gate} | {lane}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo\n")
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{lane}": {"text": "TD-1"}}}
    with pytest.raises(brief.Unreadable, match=r"\{gate\}, \{test\}"):
        brief.fill(made)
    stage = tmp_path / "grinder.stage.md"  # in a file slot's text, the {design_dir} the [a-z] pass misses
    stage.write_text("read {design_dir}\n")
    base.write_text("base: {repo} | {stage}\n")
    made["slots"]["{stage}"] = {"file": str(stage)}
    with pytest.raises(brief.Unreadable, match=r"\{design_dir\}"):
        brief.fill(made)
    made["slots"]["{design_dir}"] = {"text": "docs/design/"}  # as compose records it
    assert brief.fill(made)[0] == "base: repo | read docs/design/\n"
    base.write_text("base: {repo} | {gate}\n")  # `{pr}` after `{gate}`, as compose records them
    made["slots"] = {
        "{repo}": {"file": str(sup)},
        "{gate}": {"text": "python3 scripts/check_cadence.py --pr {pr}"},
        "{pr}": {"text": "<n>"},
    }
    assert brief.fill(made)[0] == "base: repo | python3 scripts/check_cadence.py --pr <n>\n"


@pytest.mark.unit
def test_a_record_from_before_merge_replays_its_stored_prompt(tmp_path):
    """TD-1418, design §6 (a record written before the layout slots replays its stored prompt): the
    replay check reads `{merge}` among the layout slots, so a record made before a brief named it — its base now
    naming `{merge}`, its slots not — is `Unreadable` and replays its stored prompt; one that recorded it fills it,
    `{pr}` after it."""
    from sessionorc import person_words
    from shiftlead import repoconfig

    assert "{merge}" in brief.LAYOUT_SLOTS and len(set(brief.LAYOUT_SLOTS) - set(person_words.SLOTS)) == 10
    base = tmp_path / "grinder.md"
    base.write_text("base: {repo} | gate {gate} | {merge}\n")
    sup = tmp_path / "sup.md"
    sup.write_text("repo\n")
    gate = {"text": "python3 scripts/check_cadence.py --pr {pr}"}
    made = {"base": str(base), "slots": {"{repo}": {"file": str(sup)}, "{gate}": gate, "{pr}": {"text": "<n>"}}}
    with pytest.raises(brief.Unreadable, match=r"\{merge\}"):
        brief.fill(made)
    line = repoconfig.merge_line("python3 scripts/check_cadence.py", "python3 scripts/forge.py squash-message")
    made["slots"] = {"{repo}": {"file": str(sup)}, "{gate}": gate, "{merge}": {"text": line}, "{pr}": {"text": "<n>"}}
    filled = brief.fill(made)[0]
    assert "{pr}" not in filled and line.replace("{pr}", "<n>") in filled
