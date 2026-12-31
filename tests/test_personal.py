"""The Personal repo (design §4.9f *The Personal repo*, TD-3640): the setting and its refusals, **Make one for me**,
the writer that files into a bare origin, its retries and its take, and the large files kept on the home."""

from __future__ import annotations

import asyncio
import os
import random
import shutil
import stat
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import park_ticks
from test_queue import archives
from test_rank import NOW, _age

from sessionorc import accounts, agent_common, agent_personal, board, hosts, intake, paths, personal, teamstore
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc import settings as settings_mod
from sessionorc.agent_sorter import Waiting
from sessionorc.client import AgentError, LocalClient
from sessionorc.ledgerboard import ledger as lb_ledger
from shiftlead import cli, doctor
from shiftlead.ui import entries_review


def git(at: Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(at), *args], capture_output=True, text=True, check=False)
    assert cp.returncode == 0, cp.stderr
    return cp.stdout


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path, request):
    if "agent" not in request.fixturenames:  # a home of its own for each, as the agent tests have
        monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    who = tmp_path / "gitconfig"
    who.write_text("[user]\n\tname = Person\n\temail = person@example.com\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(who))


def _make(tmp_path: Path, name: str = "personal") -> Path:
    """**Make one for me** on this machine: the checkout, its origin `~/.shiftlead/personal.git`."""
    return personal.make(str(tmp_path / name), "local")


def _origin_file(rel: str) -> str:
    return git(personal.bare_origin(), "show", f"main:{rel}")


def _origin_names() -> list[str]:
    return git(personal.bare_origin(), "ls-tree", "-r", "--name-only", "main").split()


def _entry_names() -> list[str]:
    return [n for n in _origin_names() if lb.ENTRY_FILE_RE.match(Path(n).name)]


def _file(root: Path, words: str, take: str, title: str = "Buy milk", **kw) -> str:
    return personal.file_part(root, take=take, title=title, priority="medium", words=words, **kw)


def _second_home(tmp_path: Path, monkeypatch) -> Path:
    """Another home's checkout of the same origin, its tree under a home of its own."""
    other = tmp_path / "home-b" / "errands"
    other.parent.mkdir()
    subprocess.run(["git", "clone", "-q", str(personal.bare_origin()), str(other)], check=True)
    return other


def test_make_one_for_me_on_this_machine(tmp_path):
    root = _make(tmp_path)
    assert git(root, "remote", "get-url", "origin").strip() == str(personal.bare_origin())
    readme = _origin_file("docs/ledger/README.md")
    assert "Ledgerboard: 4" in readme and f"Prefix: {personal.PREFIX}" in readme
    with pytest.raises(personal.Refused, match="there already"):
        personal.make(str(root), "local")


def test_make_one_for_me_on_github_asks_gh_for_a_private_repo(tmp_path, monkeypatch):
    said = tmp_path / "gh.log"
    bare = tmp_path / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(
        f'#!/bin/sh\necho "$@" >> {said}\n[ "$1" = repo ] && git -C "$PWD" remote add origin {bare}\nexit 0\n'
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")
    root = personal.make(str(tmp_path / "mine"), "github")
    assert "repo create mine --private" in said.read_text()
    assert "Ledgerboard: 4" in git(bare, "show", "main:docs/ledger/README.md")
    assert git(root, "rev-parse", "HEAD") == git(bare, "rev-parse", "main")


@pytest.mark.parametrize("had_folder", [False, True])
@pytest.mark.parametrize("where", ["local", "github"])
def test_a_make_that_fails_takes_back_what_it_made_and_can_be_pressed_again(tmp_path, monkeypatch, where, had_folder):
    here = tmp_path / "mine"
    if had_folder:
        here.mkdir()
    monkeypatch.setattr(personal, "gh_signed_in", lambda: True)
    real = personal._run

    def fails(argv, cwd=None):  # the GitHub name is taken, or the first push does not land
        if ("create" in argv) if where == "github" else ("push" in argv):
            raise personal.Refused("name already exists")
        real(argv, cwd)

    monkeypatch.setattr(personal, "_run", fails)
    for _ in range(2):  # the second press says why again, not that the folder is there already
        with pytest.raises(personal.Refused, match="name already exists"):
            personal.make(str(here), where)
        assert here.exists() is had_folder and not (had_folder and any(here.iterdir()))
        assert not personal.bare_origin().exists()


def test_a_github_repo_already_made_is_left_and_said(tmp_path, monkeypatch):
    monkeypatch.setattr(personal, "gh_signed_in", lambda: True)
    real = personal._run

    def fails(argv, cwd=None):
        if "create" in argv:
            return
        if "push" in argv:
            raise personal.Refused("the push failed")
        real(argv, cwd)

    monkeypatch.setattr(personal, "_run", fails)
    with pytest.raises(personal.Refused, match="the private repo mine was made on GitHub and is left there"):
        personal.make(str(tmp_path / "mine"), "github")
    assert not (tmp_path / "mine").exists()


def test_origin_moving_under_every_try_is_refused(tmp_path, monkeypatch):
    root = _make(tmp_path)
    other = _second_home(tmp_path, monkeypatch)
    real = personal._land
    tries: list[int] = []

    def moved(r, at, subject, add):  # another writer lands between every plan and its push
        tries.append(1)
        git(other, "pull", "-q", "--ff-only")
        git(other, "commit", "-q", "--allow-empty", "-m", "another")
        git(other, "push", "-q", "origin", "main")
        return real(r, at, subject, add)

    monkeypatch.setattr(personal, "_land", moved)
    with pytest.raises(personal.Refused, match="origin moved under 5 tries in a row"):
        _file(root, "buy milk", "take-1")
    assert len(tries) == personal.TRIES == 5 and not _entry_names()


def _ignoring(tmp_path: Path, whose: str, root: Path, *patterns: str) -> None:
    """Ignore rules for `patterns`: the repo's own `.gitignore`, on origin, or the person's `core.excludesFile`."""
    text = "".join(f"{x}\n" for x in patterns)
    if whose == "repo":
        (root / ".gitignore").write_text(text)
        git(root, "add", "-f", ".gitignore")
        git(root, "commit", "-q", "-m", "ignore")
        git(root, "push", "-q", "origin", "main")
    else:
        (tmp_path / "excludes").write_text(text)
        with (tmp_path / "gitconfig").open("a") as f:
            f.write(f"[core]\n\texcludesFile = {tmp_path / 'excludes'}\n")


@pytest.mark.parametrize("whose", ["repo", "person"])
def test_what_git_ignores_is_committed_all_the_same(tmp_path, whose):
    root = _make(tmp_path)
    _ignoring(tmp_path, whose, root, "*.png", "*.md", "*.yml")
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    tid = _file(root, f"see {intake.mark('shot.png')}", "t1", files=[personal.File("shot.png", shot)])
    assert {f"docs/ledger/{tid}.md", f"docs/ledger/files/{tid}/shot.png"} <= set(_origin_names())
    personal.set_priority(root, tid, "high")
    assert "High" in _origin_file(f"docs/ledger/{tid}.md")
    assert personal.land_rank(root, "docs/ledger/rank.yml", {tid: "m"}, "queue: rank (shiftlead)")
    assert tid in _origin_file("docs/ledger/rank.yml")
    personal.close(root, tid, "done")
    assert f"docs/ledger/archive/{tid}.md" in _origin_names()
    assert f"docs/ledger/{tid}.md" not in _origin_names()


def test_make_one_for_me_under_the_persons_ignore_file(tmp_path):
    _ignoring(tmp_path, "person", tmp_path, "*.md")
    _make(tmp_path)
    assert "Ledgerboard: 4" in _origin_file("docs/ledger/README.md")


def test_an_ignored_entry_left_by_a_try_that_failed_is_not_taken_for_one_at_origin(tmp_path):
    root = _make(tmp_path)
    _ignoring(tmp_path, "person", root, "*.md")

    def stops() -> None:
        raise personal.Refused("stopped before the push")

    with pytest.raises(personal.Refused, match="stopped"):
        _file(root, "buy milk", "t1", before_push=stops)
    assert not _entry_names()
    assert _file(root, "buy milk", "t1") == "ME-001" and _entry_names() == ["docs/ledger/ME-001.md"]


@pytest.mark.parametrize(
    "path, text, says",
    [
        ("docs/technical_debt.md", "# Technical debt\n", "is one file: it takes a directory"),
        (".shiftlead.yml", "ledger: notes/todo\n", "names a ledger at notes/todo, which is not there"),
        ("docs/ledger/README.md", "# L\n\nLedgerboard: 99\n", r"docs/ledger\) cannot be read: docs/ledger/README"),
    ],
)
def test_a_ledger_no_entry_could_be_filed_in_is_refused_when_the_repo_is_set(tmp_path, path, text, says):
    d, bare = tmp_path / "theirs", tmp_path / "theirs.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
    (d / path).parent.mkdir(parents=True, exist_ok=True)
    (d / path).write_text(text)
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "start")
    git(d, "remote", "add", "origin", str(bare))
    git(d, "push", "-q", "-u", "origin", "main")
    with pytest.raises(personal.Refused, match=says) as e:
        personal.ensure_ledger(d)
    assert "boards" not in str(e.value)  # the home's own tree is not the person's to read about
    assert git(bare, "rev-parse", "main") == git(d, "rev-parse", "HEAD")


def test_use_a_repo_i_have_refuses_in_the_designs_words(tmp_path, monkeypatch):
    def repo(name: str, origin: bool = True) -> Path:
        d = tmp_path / name
        subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
        git(d, "commit", "-q", "--allow-empty", "-m", "start")
        if origin:
            bare = tmp_path / f"{name}.git"
            subprocess.run(["git", "clone", "-q", "--bare", str(d), str(bare)], check=True)
            git(d, "remote", "add", "origin", str(bare))
        return d

    none = lambda _root: ""  # noqa: E731
    with pytest.raises(personal.Refused, match="not in a git checkout"):
        personal.check(str(tmp_path), none)
    with pytest.raises(personal.Refused, match="no origin"):
        personal.check(str(repo("alone", origin=False)), none)
    pinned = repo("pinned")
    (pinned / "docs").mkdir()
    (pinned / "docs" / "cadence.toml").write_text('[agent-cadence]\ncommit = "abc1234"\n')
    with pytest.raises(personal.Refused, match="it takes its changes by pull request: pick a plain one"):
        personal.check(str(pinned), none)
    with pytest.raises(personal.Refused, match="the team grind services it"):
        personal.check(str(repo("worked")), lambda _root: "grind")
    monkeypatch.setattr(personal.gatesweep, "forge_visibility", lambda *_: "public")
    with pytest.raises(personal.Refused, match="public"):
        personal.check(str(repo("shown")), none)
    monkeypatch.setattr(personal.gatesweep, "forge_visibility", lambda *_: "private")
    plain = repo("plain")
    assert personal.check(str(plain), none) == plain.resolve()
    personal.ensure_ledger(plain)  # one with no ledger gets one in the home's first commit, on origin
    assert "Ledgerboard: 4" in git(tmp_path / "plain.git", "show", "main:docs/ledger/README.md")
    assert not (plain / "docs").exists()  # the person's checkout is never written


def test_two_homes_filing_at_once_get_two_numbers(tmp_path, monkeypatch):
    root = _make(tmp_path)
    other = _second_home(tmp_path, monkeypatch)
    first = _file(root, "one", "t1")
    real = personal._land
    raced: list[str] = []

    def land(r, at, subject, add):  # the other home files between this one's plan and its push
        if not raced:
            raced.append("")
            monkeypatch.setattr(personal, "_land", real)
            monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home-b"))
            raced[0] = _file(other, "two", "t2")
            monkeypatch.setenv("SHIFTLEAD_HOME", home)
        return real(r, at, subject, add)

    home = str(paths.home())
    monkeypatch.setattr(personal, "_land", land)
    third = _file(root, "three", "t3")
    assert len({first, raced[0], third}) == 3
    assert len(_entry_names()) == 3


def test_a_push_origin_took_and_nobody_heard_is_one_entry(tmp_path, monkeypatch):
    root = _make(tmp_path)
    other = _second_home(tmp_path, monkeypatch)
    real = personal._land

    def deaf(r, at, subject, add):
        assert real(r, at, subject, add)
        raise personal.Refused("origin could not be reached (the answer was lost)")

    monkeypatch.setattr(personal, "_land", deaf)
    with pytest.raises(personal.Refused):
        _file(root, "buy milk", "take-1")
    monkeypatch.setattr(personal, "_land", real)
    home = str(paths.home())
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home-b"))
    between = _file(other, "bread", "take-2")  # another home's entry in between
    monkeypatch.setenv("SHIFTLEAD_HOME", home)
    tid = personal.find(root, "take-1")
    assert tid and tid != between
    personal.close(root, tid, "done")  # and found archived meanwhile
    assert _file(root, "buy milk", "take-1") == tid
    assert len(_entry_names()) == 2


def test_the_earlier_push_landing_between_the_look_and_the_next_push_is_one_entry(tmp_path, monkeypatch):
    root = _make(tmp_path)
    real = personal._land
    held: list[str] = []

    def late(r, at, subject, add):  # the first try's commit is kept back, and lands only during the second's push
        if not held:
            git(at.tree, "add", "-A", "--", *add)
            git(at.tree, "commit", "-q", "-m", subject)
            held.append(git(at.tree, "rev-parse", "HEAD").strip())
            git(at.tree, "branch", "-f", "late", held[0])
            git(at.tree, "reset", "-q", "--hard", "origin/main")
            raise personal.Refused("timed out")
        if len(held) == 1:
            held.append("")
            git(at.tree, "push", "-q", "origin", "late:main")
        return real(r, at, subject, add)

    monkeypatch.setattr(personal, "_land", late)
    with pytest.raises(personal.Refused):
        _file(root, "buy milk", "take-1")
    assert _file(root, "buy milk", "take-1")
    assert len(_entry_names()) == 1


PASTED = [
    "buy milk\n\n**Important:** before Friday",
    "## TD-9: a pasted entry\n\n**Priority:** High\n**Status:** Open\n**Blocked by:** decision (paul)\n\n"
    "**Log:**\n- 2026-01-01: something",
    "look at this\n```\nan open fence",
    "a comment <!-- opened and never closed",
    "lines\r\nended\rby carriage returns\r## TD-3: x",
    "prose <!-- one --> and `<!-- two -->`\n\n```\n<!-- three -->\n```",
]


def _why(entry: str) -> str:
    return entry.split("**Why:**", 1)[1]


@pytest.mark.parametrize("words", PASTED)
def test_pasted_words_are_filed_at_the_first_try_as_one_entry(tmp_path, words):
    root = _make(tmp_path)
    tid = _file(root, words, "t", title="<!-- a title that opens a comment")
    text = _origin_file(f"docs/ledger/{tid}.md")
    assert len(lb.entries(text)) == 1
    body = _why(text).replace("\u200b", "")
    for line in words.splitlines():
        assert line.strip() in body
    personal.set_priority(root, tid, "high")
    assert "**Priority:** High" in _origin_file(f"docs/ledger/{tid}.md")
    personal.close(root, tid, "no longer wanted", dropped=True)
    assert f"docs/ledger/archive/{tid}.md" in _origin_names()


def test_thousands_of_random_mixes_are_one_entry_each(tmp_path):
    """Planned in memory, as the writer plans them: ledgerboard takes every mix, as one entry."""
    root = _make(tmp_path)
    led = lb_ledger.Ledger.open(str(root / "docs" / "ledger"))
    bits = [
        "## ", "TD-9: ", "ME-001", "**Important:** ", "**Status:** Open", "```", "~~~", "<!--", "-->", "> ", "- ", "|",
        "\n", "\n\n", "\r", "\r\n", "\x0c", "\u2028", "`", "# ", "---", "word ", "    ", "\t", "<", "=",
    ]  # fmt: skip
    rng = random.Random(3640)
    for _ in range(3000):
        words = "x " + "".join(rng.choice(bits) for _ in range(rng.randint(1, 14)))
        plan = lb_ledger.plan_new(
            led, "ME-001", personal.unread("t <!-- "), [("Priority", "Medium"), ("Type", "feature")],
            [("Why", personal.quoted(words))], take="t",
        )  # fmt: skip
        (text,) = plan.changes.values()
        assert len(lb.entries(text)) == 1, repr(words)


def test_the_quote_is_drawn_as_typed_and_escapes_html():
    from shiftlead.ui.render import render

    words = "say <!-- hi --> and `<!-- code -->`\n\n```\n<!-- fenced -->\n```\n<b>bold</b>"
    html = render(personal.quoted(words))
    assert "<blockquote>" in html and "<b>bold</b>" not in html and "&lt;b&gt;bold" in html
    assert html.replace("\u200b", "").count("&lt;!--") == 3
    assert "&amp;lt;" not in html and "&gt; say" not in html


# -- the intake -----------------------------------------------------------------------------------------


async def _set(person, tmp_path: Path, agent) -> Path:
    await park_ticks(agent)
    got = await person.call("personal_set", make="local", folder=str(tmp_path / "errands"))
    return Path(got["repo"])


def _seed(nid: str, words: str, **part) -> str:
    p = intake.new_part(nid, 1, words, state="ready", place=intake.PERSONAL, **part)
    intake.write_note(
        {"id": nid, "words": words, "at": datetime.now(UTC).isoformat(), "place": "", "priority": "medium",
         "team": "", "draft": "", "files": [], "source": "page", "state": "sorted", "why": "", "parts": [p]}
    )  # fmt: skip
    return p["id"]


async def _part(person, pid: str) -> dict:
    return next(p for n in (await person.call("intake"))["notes"] for p in n["parts"] if p["id"] == pid)


async def test_with_none_set_a_personal_part_is_refused_and_ready_once_one_is(agent, tmp_path):
    pid = _seed("n-00000001", "buy milk")
    async with LocalClient() as me:
        assert (await me.call("intake"))["personal"] is False
        with pytest.raises(AgentError, match="No project fits this"):
            await me.call("intake_act", part=pid, act="approve")
        (got,) = (await me.call("intake_approve", parts=[pid]))["results"]
        assert not got["sent"]
        with pytest.raises(AgentError, match="no Personal repo"):
            await me.call("intake_add", words="x", place="personal")
        root = await _set(me, tmp_path, agent)
        assert str(root) in hosts.local_host().repos()
        assert (await me.call("intake"))["personal"] is True
        assert root.name not in (await me.call("intake"))["repos"]
        got = await me.call("intake_act", part=pid, act="approve")
        assert got["state"] == "filed" and got["sent"] and got["entry"] == "ME-001"
        assert "> buy milk" in _origin_file("docs/ledger/ME-001.md")
        assert (await _part(me, pid))["entry"] == "ME-001"
        # the writer never writes the person's checkout, dirty or clean; the pull brings it up
        (root / "scratch.txt").write_text("mine")
        assert not (root / "docs" / "ledger" / "ME-001.md").exists()
        git(root, "pull", "-q", "--ff-only")
        assert (root / "docs" / "ledger" / "ME-001.md").exists()
        await me.call("personal_set", clear=True)
        assert (await me.call("intake"))["personal"] is False
        assert (root / "docs" / "ledger" / "ME-001.md").exists()  # Clear deletes nothing


async def test_a_note_that_named_personal_is_filed_with_no_approval(agent, tmp_path):
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        nid = (await me.call("intake_add", words="buy a lamp", place="personal"))["id"]
        note = intake.read_note(nid)
        assert intake.apply_answer(note, [intake.new_part(nid, 1, "buy a lamp", state="ready", place=intake.PERSONAL)])
        intake.write_note(note)
        await agent._personal_pass(datetime.now(UTC))
        await agent._personal_wait(f"{nid}.1")
        assert (await _part(me, f"{nid}.1"))["state"] == "filed"


async def test_a_part_the_person_put_words_to_waits_for_approve_and_so_does_all_read_from_it(agent, tmp_path):
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        pid = _seed("n-00000007", "buy a lamp", take="t-7", pushed=True)
        note = intake.read_note("n-00000007")
        note["place"] = intake.PERSONAL
        note["parts"][0].update(state="failed", why="offline", next_try="")
        intake.write_note(note)
        await me.call("intake_act", part=pid, act="fix", words="and a bulb")
        note = intake.read_note("n-00000007")
        again = [
            {"words": w, "title": w, "place": intake.PERSONAL, "priority": "medium", "question": "", "files": []}
            for w in ("buy a lamp", "buy a bulb")
        ]
        agent._sorter_put(Waiting(note, note["parts"][0], reread=True), again)
        intake.write_note(note)
        await agent._personal_pass(datetime.now(UTC))
        parts = intake.read_note("n-00000007")["parts"]
        assert [p["state"] for p in parts] == ["ready", "ready"] and not _entry_names()
        assert (parts[0]["take"], parts[0]["pushed"]) == ("t-7", True)
        for p in parts:
            assert (await me.call("intake_act", part=p["id"], act="approve"))["state"] == "filed"
        assert len(_entry_names()) == 2


@pytest.mark.parametrize("dead", ["refused", "network"])
async def test_a_push_that_does_not_land_keeps_the_part_and_files_it_once_later(agent, tmp_path, dead):
    pid = _seed("n-00000002", "buy milk")
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        bare = personal.bare_origin()
        if dead == "refused":
            hook = bare / "hooks" / "pre-receive"
            hook.write_text("#!/bin/sh\necho 'no thanks' >&2\nexit 1\n")
            hook.chmod(0o755)
        else:
            away = bare.with_name("away.git")
            bare.rename(away)
        got = await me.call("intake_act", part=pid, act="approve")
        assert got["state"] == "failed" and got["why"]
        part = await _part(me, pid)
        assert part["tries"] == 1 and not part["refused"]
        now = datetime.now(UTC)
        await agent._personal_pass(now)  # not due yet
        assert (await _part(me, pid))["tries"] == 1
        await agent._personal_pass(now + timedelta(minutes=2))
        await agent._personal_wait(pid)
        assert (await _part(me, pid))["tries"] == 2
        if dead == "refused":
            # a push was sent: Drop it looks first, finds nothing, and drops
            (bare / "hooks" / "pre-receive").unlink()
        else:
            away.rename(bare)
        got = await me.call("intake_act", part=pid, act="try_again")
        assert got["state"] == "filed"
        assert len(_entry_names()) == 1


@pytest.mark.parametrize("act", ["drop", "fix"])
async def test_drop_and_fix_are_refused_where_it_is_found_or_cannot_be_looked_for(agent, tmp_path, monkeypatch, act):
    pid = _seed("n-00000003", "buy milk")
    real = personal._land

    def deaf(r, at, subject, add):
        assert real(r, at, subject, add)
        raise personal.Refused("the answer was lost")

    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        monkeypatch.setattr(personal, "_land", deaf)
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "failed"
        monkeypatch.setattr(personal, "_land", real)
        bare = personal.bare_origin()
        away = bare.with_name("away.git")
        bare.rename(away)
        more = {"place": "personal"} if act == "fix" else {}
        with pytest.raises(AgentError, match="cannot be reached to look"):
            await me.call("intake_act", part=pid, act=act, **more)
        away.rename(bare)
        with pytest.raises(AgentError, match="filed in Personal after all"):
            await me.call("intake_act", part=pid, act=act, **more)
        part = await _part(me, pid)
        assert part["state"] == "filed" and part["entry"] == "ME-001"


async def test_drop_acts_at_once_where_nothing_was_pushed(agent, tmp_path):
    pid = _seed("n-00000004", "buy milk")
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        bare = personal.bare_origin()
        bare.rename(bare.with_name("away.git"))
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "failed"
        assert (await me.call("intake_act", part=pid, act="drop"))["state"] == "dropped"


async def test_an_entry_ledgerboard_refuses_is_not_tried_by_the_clock(agent, tmp_path, monkeypatch):
    pid = _seed("n-00000005", "buy milk")

    def refuse(*a, **k):
        raise lb.Refused("no")

    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        monkeypatch.setattr(personal.lb_ledger, "plan_new", refuse)
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "failed"
        part = await _part(me, pid)
        assert part["refused"] and not part["next_try"]
        await agent._personal_pass(datetime.now(UTC) + timedelta(days=2))
        assert (await _part(me, pid))["tries"] == 1


async def test_a_home_stopped_after_the_push_ends_with_one_entry(agent, tmp_path):
    pid = _seed("n-00000006", "buy milk", take="t-6", pushed=True)
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
        _file(root, "buy milk", "t-6")
        note = intake.read_note("n-00000006")
        note["parts"][0]["state"] = "sending"  # left so by the home that stopped
        intake.write_note(note)
        await agent._intake_resume()
        await agent._personal_pass(datetime.now(UTC))
        await agent._personal_wait(pid)
        part = await _part(me, pid)
        assert part["state"] == "filed" and part["entry"] == "ME-001" and len(_entry_names()) == 1


async def test_a_large_file_stays_on_the_home_and_is_kept_while_the_entry_is_open(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(personal, "FILE_MAX", 100)
    draft = paths.attachments_dir() / "draft-0000000a"
    draft.mkdir(parents=True)
    (draft / "small.txt").write_text("small")
    (draft / "big.bin").write_bytes(b"x" * 500)
    words = f"see {intake.mark('small.txt')} and {intake.mark('big.bin')}"
    pid = _seed("n-00000007", words)
    note = intake.read_note("n-00000007")
    note["draft"] = draft.name
    intake.write_note(note)
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "filed"
        text = _origin_file("docs/ledger/ME-001.md")
        part = await _part(me, pid)
        kept = paths.attachments_dir() / part["big"] / "big.bin"
        assert "[small.txt](files/ME-001/small.txt)" in text and str(kept) in text
        assert "docs/ledger/files/ME-001/small.txt" in _origin_names()
        assert "docs/ledger/files/ME-001/big.bin" not in _origin_names()
        claim = agent_common.read_draft_claim(kept.parent)
        assert claim["entries"] == ["ME-001"] and claim["repo"] == root.name
        # a home stopped between the push and the claim claims at its next start
        agent_common.write_draft_claim(kept.parent, {"by": claim["by"], "at": claim["at"]})
        await agent._intake_resume()
        assert agent_common.read_draft_claim(kept.parent)["entries"] == ["ME-001"]
        from sessionorc.agent_tick import _prune_drafts

        git(root, "pull", "-q", "--ff-only")
        shutil.rmtree(draft)
        intake.delete_note("n-00000007")
        later = datetime.now(UTC) + timedelta(days=40)
        _prune_drafts(later, 14, set())
        assert kept.is_file()
        personal.close(root, "ME-001", "done")
        git(root, "pull", "-q", "--ff-only")
        _prune_drafts(later, 14, set())
        assert kept.is_file()
        _prune_drafts(later + timedelta(days=15), 14, set())
        assert not kept.exists()


@pytest.mark.parametrize("act", ["drop", "approve"])
async def test_a_press_on_another_part_during_a_large_copy_is_not_undone(agent, tmp_path, monkeypatch, act):
    monkeypatch.setattr(personal, "FILE_MAX", 100)
    draft = paths.attachments_dir() / "draft-0000000b"
    draft.mkdir(parents=True)
    (draft / "big.bin").write_bytes(b"x" * 500)
    nid = "n-00000008"
    first = _seed(nid, "the big one", files=["big.bin"])
    note = intake.read_note(nid)
    note["draft"] = draft.name
    note["parts"].append(intake.new_part(nid, 2, "buy milk", state="ready", place=intake.PERSONAL))
    intake.write_note(note)
    second = note["parts"][1]["id"]
    copying, go = threading.Event(), threading.Event()
    real_copy, real_land = shutil.copyfile, personal._land

    def held(src, dst, **kw):
        if Path(dst).name == ".big.bin.part":
            copying.set()
            assert go.wait(20)
        return real_copy(src, dst, **kw)

    def deaf(r, at, subject, add):  # the second part's push lands and the answer is lost
        assert real_land(r, at, subject, add)
        raise personal.Refused("the answer was lost")

    async with LocalClient() as me, LocalClient() as other:
        await _set(me, tmp_path, agent)
        monkeypatch.setattr(agent_personal.shutil, "copyfile", held)
        press = asyncio.create_task(me.call("intake_act", part=first, act="approve"))
        assert await asyncio.to_thread(copying.wait, 20)
        if act == "approve":
            monkeypatch.setattr(personal, "_land", deaf)
            assert (await other.call("intake_act", part=second, act="approve"))["state"] == "failed"
            monkeypatch.setattr(personal, "_land", real_land)
        else:
            assert (await other.call("intake_act", part=second, act="drop"))["state"] == "dropped"
        before = await _part(other, second)
        go.set()
        assert (await press)["state"] == "filed"
        assert await _part(other, second) == before
        if act == "approve":
            assert (await other.call("intake_act", part=second, act="try_again"))["state"] == "filed"
            assert len(_entry_names()) == 2


async def test_a_repo_a_team_services_is_refused_by_the_home(agent, tmp_path):
    root = _make(tmp_path)
    doc = {**settings_mod.load(), "cut_over": "2026-12-01"}
    teamstore.new(doc, "grind", label=None, repo=root.name, host="h", flow="build")
    settings_mod.save(doc)
    async with LocalClient() as me:
        await park_ticks(agent)
        with pytest.raises(AgentError, match="the team grind services it"):
            await me.call("personal_set", repo=str(root))


async def test_a_setting_saved_while_the_roster_is_written_is_kept(agent, tmp_path, monkeypatch):
    real = agent_personal._roster_add

    def meanwhile(path):
        settings_mod.save({**settings_mod.load(), "cut_over": "2026-12-01"})
        real(path)

    monkeypatch.setattr(agent_personal, "_roster_add", meanwhile)
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
    doc = settings_mod.load()
    assert doc["cut_over"] == "2026-12-01" and doc["personal"]["repo"] == str(root)


async def test_the_accounts_call_it_personal_with_its_titles(agent, tmp_path):
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
    readings = {str(root): {"ledger": {"entries": [{"id": "ME-001", "title": "Buy milk"}]}}}
    got = accounts.repo_accounts([str(root)], readings, settings_mod.load())
    assert [(a["repo"], a["entries"]) for a in got] == [("Personal", [{"id": "ME-001", "title": "Buy milk"}])]


async def test_no_team_is_made_on_it(agent, tmp_path):
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
        settings_mod.save({**settings_mod.load(), "cut_over": "2026-12-01"})
        with pytest.raises(AgentError, match="no team works it"):
            await me.call("team_new", name="errands", repo=root.name, flow="build")


async def test_the_flush_of_a_rank_move_opens_no_pull_request(agent, tmp_path, monkeypatch):
    async with LocalClient() as me:
        root = await _set(me, tmp_path, agent)
    first, second = _file(root, "one", "a"), _file(root, "two", "b", title="Buy bread")
    git(root, "pull", "-q", "--ff-only")
    led = ledger_mod.reading(root, NOW, with_history=False)
    agent._repos = {str(root): {"name": root.name, "root": str(root), "remote": "", "ledger": led, "prs": {"open": []}}}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(NOW)
    moved = await agent.rpc_rank_move(
        ids=[f"{root.name}#{second}"], prev=None, next=f"{root.name}#{first}", scope=root.name
    )
    assert moved["moved"]

    def a_pull_request(*a):
        raise AssertionError("a rank move on Personal opened a pull request")

    monkeypatch.setattr(board, "land_rank", a_pull_request)
    _age(agent)
    agent._rank_flush(list(agent._queue["cards"]), agent._rank_repos())
    state = agent.rank_store.load()
    assert state["intents"] == [] and state["not_landed"] == {}
    assert second in _origin_file("docs/ledger/rank.yml")


async def test_a_slow_gh_does_not_hold_the_settings_page(agent, tmp_path, monkeypatch):
    said = tmp_path / "gh.log"
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    # GitHub is slow to answer `auth status`; what `gh` holds on this machine is read at once
    gh.write_text(f'#!/bin/sh\necho "$@" >> {said}\n[ "$2" = status ] && exec sleep 8\necho not-a-real-token\n')
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")
    async with LocalClient() as me:
        await park_ticks(agent)
        got = await asyncio.wait_for(me.call("personal_read"), 4)
    assert got["gh"] is True and "not-a-real-token" not in str(got)
    assert said.read_text().splitlines() == ["auth token"]


async def test_a_roster_line_by_a_symlink_is_the_same_checkout(agent, tmp_path):
    root = _make(tmp_path)
    link = tmp_path / "notes"
    link.symlink_to(root)
    registry = hosts.local_host().repos_registry
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(f"{link}\n")
    async with LocalClient() as me:
        await park_ticks(agent)
        await me.call("personal_set", repo=str(link))
        assert hosts.local_host().repos() == [str(link)]  # no second line for the one checkout
        assert agent._intake_repos() == {} and agent._is_personal(link)
        got = accounts.repo_accounts([str(link)], {}, settings_mod.load())
        assert [a["repo"] for a in got] == ["Personal"]
        settings_mod.save({**settings_mod.load(), "cut_over": "2026-12-01"})
        with pytest.raises(AgentError, match="no team works it"):
            await me.call("team_new", name="errands", repo="notes", flow="build")


async def test_a_team_that_names_the_link_services_the_checkout(agent, tmp_path):
    root = _make(tmp_path)
    link = tmp_path / "notes"
    link.symlink_to(root)
    registry = hosts.local_host().repos_registry
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(f"{link}\n")
    doc = {**settings_mod.load(), "cut_over": "2026-12-01"}
    teamstore.new(doc, "grind", label=None, repo="notes", host="h", flow="build")
    settings_mod.save(doc)
    async with LocalClient() as me:
        await park_ticks(agent)
        with pytest.raises(AgentError, match="the team grind services it"):
            await me.call("personal_set", repo=str(root))


async def test_it_is_filed_where_git_has_no_identity(agent, tmp_path, monkeypatch):
    who = tmp_path / "no-identity"
    who.write_text("[user]\n\tuseConfigOnly = true\n")  # no name, and none guessed from the machine
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(who))
    pid = _seed("n-00000001", "buy milk")
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "filed"
    assert git(personal.bare_origin(), "log", "-1", "--format=%an <%ae>").strip() == "ShiftLead <shiftlead@localhost>"


def test_doctor_and_ao_repo_ask_it_for_no_seam():
    lack = {"key": "pin", "words": "unserved: no agent-cadence — `ao repo add /e --adopt`"}
    seams = {"ledger": {"state": "ok", "entries": 2}, "serve": {"ok": False, "lacks": [lack]}, "warnings": ["no gate"]}
    reading = {"name": "errands", "root": "/e", "seams": seams, "personal": True, "prs": {}, "ledger": {}}
    (row,) = doctor.repos({"/e": reading})
    assert row["verdict"] == doctor.OK and "ledger 2 entries" in row["text"]
    assert "unserved" not in row["text"] and "no gate" not in row["text"]
    assert "unserved" not in cli._repo_line(reading)
    # any other repo with the same reading is still told
    other = {**reading, "personal": False}
    assert doctor.repos({"/e": other})[0]["verdict"] == doctor.LACKING
    assert "unserved: no agent-cadence" in cli._repo_line(other)
    broken = {**reading, "seams": {**seams, "ledger": {"state": "unparsable", "path": "docs/ledger", "why": "bad"}}}
    (row,) = doctor.repos({"/e": broken})
    assert row["verdict"] == doctor.LACKING and "cannot be read — bad" in row["text"] and "--adopt" not in row["text"]


async def _cards(person) -> list[dict]:
    """The section's cards, drawn from the home's own reading as the Queue page draws them."""
    got = entries_review.view(await person.call("intake"), datetime.now(UTC))
    return [c for group in got["groups"].values() for c in group]


@pytest.mark.parametrize("question", ["", "When by?"])
async def test_every_button_of_a_personal_part_that_may_be_an_entry_is_taken(agent, tmp_path, question):
    as_is = [{"label": "File it later", "kind": "as_is", "place": ""}] if question else []
    asked = {"seen": "errands#ME-009", "question": question, "answers": as_is}
    pid = _seed("n-00000001", "buy milk", **asked)
    note = intake.read_note("n-00000001")
    note["parts"][0]["state"] = "clarify"
    intake.write_note(note)
    async with LocalClient() as me:
        await _set(me, tmp_path, agent)
        (card,) = await _cards(me)
        new = "No, it is new" if question else "No, send it"
        assert [a["label"] for a in card["answers"]] == ["Yes, drop it", new]
        got = await me.call("intake_act", part=pid, act="answer", choice=card["answers"][1]["choice"])
        if not question:
            assert got["state"] == "filed" and got["entry"] == "ME-001"
            return
        (card,) = await _cards(me)  # the part's own question is what is left, its `as_is` answer drawn
        assert [a["label"] for a in card["answers"]] == ["File it later"]
        got = await me.call("intake_act", part=pid, act="answer", pick=card["answers"][0]["pick"])
        assert got["state"] == "filed" and "Still open, to decide later: When by?" in _origin_file(
            "docs/ledger/ME-001.md"
        )


@pytest.mark.parametrize("link", [False, True])
async def test_a_seen_of_personals_is_named_as_the_queue_names_it(agent, tmp_path, link):
    async with LocalClient() as me:
        root = _make(tmp_path)
        if link:
            (tmp_path / "notes").symlink_to(root)
            registry = hosts.local_host().repos_registry
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text(f"{tmp_path / 'notes'}\n")
        await park_ticks(agent)
        await me.call("personal_set", repo=str(root))
        name = "notes" if link else root.name
        pid = _seed("n-00000001", "buy milk")
        note = intake.read_note("n-00000001")
        note["parts"][0]["state"] = "rereading"
        fields = {
            "words": "buy milk",
            "title": "Buy milk",
            "place": intake.PERSONAL,
            "priority": "medium",
            "question": "",
            "answers": [],
            "seen": "Personal#ME-009",
            "files": [],
        }
        agent._sorter_put(Waiting(note, note["parts"][0], reread=True), [fields])
        intake.write_note(note)
        assert (await _part(me, pid))["seen"] == f"{name}#ME-009"
        titles = {f"{name}#ME-009": "Milk"}
        (card,) = entries_review.view(await me.call("intake"), datetime.now(UTC), titles)["groups"]["clarify"]
        assert card["question"]["href"] == f"/queue#{name}%23ME-009"
        # a checkout whose folder is `personal` is the part's own place, so its id stands alone
        assert card["question"]["link"] == f"{name}#ME-009, “Milk”".removeprefix("personal#")


async def test_a_large_files_claim_names_the_repo_as_a_symlinked_roster_line_does(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(personal, "FILE_MAX", 100)
    root = _make(tmp_path)
    (tmp_path / "notes").symlink_to(root)
    registry = hosts.local_host().repos_registry
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(f"{tmp_path / 'notes'}\n")
    draft = paths.attachments_dir() / "draft-0000000b"
    draft.mkdir(parents=True)
    (draft / "big.bin").write_bytes(b"x" * 500)
    pid = _seed("n-00000008", f"see {intake.mark('big.bin')}")
    note = intake.read_note("n-00000008")
    note["draft"] = draft.name
    intake.write_note(note)
    async with LocalClient() as me:
        await park_ticks(agent)
        await me.call("personal_set", repo=str(root))
        assert (await me.call("intake_act", part=pid, act="approve"))["state"] == "filed"
        folder = paths.attachments_dir() / (await _part(me, pid))["big"]
    claim = agent_common.read_draft_claim(folder)
    assert claim["repo"] == "notes"
    from sessionorc.agent_tick import _entries_archived

    personal.close(root, "ME-001", "done")
    git(root, "pull", "-q", "--ff-only")
    assert _entries_archived(claim["repo"], claim["entries"])


async def test_the_sign_in_is_kept_and_asked_again_beside_the_answer(agent, tmp_path, monkeypatch):
    """§4.9f *Setting it*, TD-4780: the first read waits for `gh`; a later one answers at once from what is kept, and
    where that is over a minute old asks once, however many reads come; the changed answer shows on the read after."""
    said, hold, out = tmp_path / "gh.log", tmp_path / "hold", tmp_path / "signed-out"
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(
        f"#!/bin/sh\necho x >> {said}\nwhile [ -e {hold} ]; do sleep 0.05; done\n[ -e {out} ] && exit 1\nexit 0\n"
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")

    def asked() -> int:
        return len(said.read_text().splitlines())

    async def answer(me) -> bool:
        return (await asyncio.wait_for(me.call("personal_read"), 4))["gh"]

    async with LocalClient() as me:
        await park_ticks(agent)
        hold.touch()
        first = asyncio.create_task(me.call("personal_read"))
        await asyncio.sleep(0.3)
        assert not first.done(), "the first read waits"
        hold.unlink()
        assert (await asyncio.wait_for(first, 4))["gh"] is True and asked() == 1
        assert await answer(me) and asked() == 1  # kept: nothing is asked within the minute
        out.touch()
        hold.touch()
        agent._gh_kept = (True, agent._gh_kept[1] - agent_personal.GH_KEPT - 1)
        assert [await answer(me) for _ in range(3)] == [True, True, True]  # at once, while `gh` is held
        hold.unlink()
        await asyncio.wait_for(asyncio.shield(agent.__dict__["_gh_asking"]), 4)
        assert asked() == 2, "one asking, however many reads came"
        assert await answer(me) is False and asked() == 2


async def test_a_refused_make_on_github_makes_the_next_read_ask(agent, tmp_path, monkeypatch):
    said = tmp_path / "gh.log"
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f'#!/bin/sh\necho "$2" >> {said}\n[ "$2" = token ] && exit 0\nexit 1\n')
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")
    async with LocalClient() as me:
        await park_ticks(agent)
        assert (await me.call("personal_read"))["gh"] is True
        with pytest.raises(AgentError):
            await me.call("personal_set", make="github", folder=str(tmp_path / "mine"))
        assert (await me.call("personal_read"))["gh"] is True
    assert said.read_text().splitlines() == ["token", "status", "token"]


async def test_setting_moving_and_clearing_it_sends_one_repos_event_for_each_repo_it_changed(
    agent, tmp_path, monkeypatch
):
    """Which repo is the Personal one is read as a reading answers, so only an event tells an open page, and a load
    that draws from the events run (design §4.5 *The Repo page's own time*, TD-4774)."""
    await park_ticks(agent)
    one, two, other = (str(tmp_path / n) for n in ("one", "two", "other"))
    for root in (one, two, other):
        Path(root).mkdir()
    here = hosts.local_host()
    monkeypatch.setattr(type(here), "repos", lambda self: [one, two, other], raising=False)
    for root in (one, two, other):
        agent._repos[root] = {"name": Path(root).name, "root": root}
    sent: list[tuple[str, bool]] = []

    async def broadcast(event):
        if event["event"] == "repos":
            sent.append((event["root"], bool(event["repo"].get("personal"))))

    monkeypatch.setattr(agent, "_broadcast", broadcast)

    async def write(path: str) -> list[tuple[str, bool]]:
        sent.clear()
        await agent._personal_write(path)
        return sorted(sent)

    assert await write(one) == [(one, True)]
    assert await write(two) == [(one, False), (two, True)]
    assert await write(two) == [], "nothing changed"
    assert await write("") == [(two, False)]
