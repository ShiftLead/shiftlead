"""TD-3596, design §4.4b *An answer is one write to one file*, *Asking is one write too* and *Done… and Back to
design… write the entry too*: in a moved repo every press writes the entry alone, landed as one pull request that
agent-cadence's one verdict (`person_pr_verdict`) makes again from its base."""

from __future__ import annotations

import asyncio
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import park_ticks, served

from sessionorc import board, board_moved, ledgerboard
from sessionorc import ledger as ledger_mod
from sessionorc.client import AgentError, LocalClient
from sessionorc.ledgerboard import ledger as lb_ledger
from shiftlead import cli, stage_acts
from shiftlead.stagerecord import StageStore, new_record
from shiftlead.ui import app as uiapp

README = "# Ledger\n\nLedgerboard: 4\nPeople: paul\n\n"
TODAY = datetime.now(UTC).date()


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def entry(n: int, title: str = "A window to keep", blocked: str = "", body: str = "", **fields: str) -> str:
    head = {"Priority": "Low", "Type": "debt", "Added": "2026-11-01", "Owner": "grinder", "Kind": "build",
            "Status": "Open", **{k.replace("_", " "): v for k, v in fields.items()}}  # fmt: skip
    if blocked:
        head["Blocked by"] = blocked
    lines = "\n".join(f"**{k}:** {v}" for k, v in head.items())
    return f"## TD-{n}: {title}\n\n{lines}\n\n**Why:** a test's.\n\n**Fix:** fix it.\n\n**Done when:** fixed.\n{body}"


GO_HOLD = "Go — I do it (default) | Hold: <note>"


def ask(extra: str = "", answers: str = GO_HOLD, lifts: str = "Go", log: str = "") -> str:
    got = f"\n**Ask:** Do it?\n\n**Answers:** {answers}\n\n**Lifts:** {lifts}\n{extra}"
    return got + (f"\n**Log:**\n{log}\n" if log else "")


ASKED = f"- {(TODAY - timedelta(days=1)).isoformat()}: gate added: decision (paul)"


def make(tmp_path: Path, forge, entries: dict[int, str], readme: str = README, files: dict | None = None) -> Path:
    root = tmp_path / "repo"
    (root / "docs" / "ledger" / "archive").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "docs" / "ledger" / "README.md").write_text(readme)
    (root / "docs" / "ledger" / "archive" / ".keep").write_text("")
    for n, text in entries.items():
        (root / "docs" / "ledger" / f"TD-{n}.md").write_text(text)
    for rel, text in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    served(root)
    (root / "docs" / "technical_debt.md").unlink(missing_ok=True)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    forge(root)
    return root


def tree(root: Path, rev: str) -> dict[str, str]:
    names = git(root, "ls-tree", "-r", "--name-only", rev, "--", "docs").splitlines()
    return {p: git(root, "show", f"{rev}:{p}") + "\n" for p in names}


def show(root: Path, path: str, rev: str = "origin/main") -> str:
    git(root, "fetch", "-q", "origin")
    return git(root, "show", f"{rev}:{path}")


def origin_entry(root: Path, n: int) -> str:
    return show(root, f"docs/ledger/TD-{n}.md")


def head(root: Path) -> str:
    git(root, "fetch", "-q", "origin")
    return git(root, "rev-parse", "origin/main")


def passes(root: Path) -> str:
    """Origin's head commit, checked against its parent by the one verdict (§4.4b *One verdict passes the tool's own
    pull requests*); its subject, the forge's number off."""
    git(root, "fetch", "-q", "origin")
    subject = re.sub(r" \(#\d+\)$", "", git(root, "log", "-1", "--format=%s", "origin/main"))
    got = ledgerboard.ledger.person_pr_verdict(tree(root, "origin/main~1"), tree(root, "origin/main"), subject)
    assert got["carve_out"], got["review"]
    return subject


def reading(root: Path) -> dict:
    return ledger_mod.reading(root, datetime.now(UTC), with_history=False)


async def home(agent, root: Path, monkeypatch) -> str:
    async def held() -> None:  # the reading is this test's: the tick reads no registry over it
        return None

    monkeypatch.setattr(agent, "_refresh_repos", held)
    monkeypatch.setattr(agent, "_read_ledger", lambda root, old_led, *a, **kw: (dict(old_led), []))
    await park_ticks(agent)
    read_again(agent, root)
    return str(root)


def read_again(agent, root: Path) -> None:
    git(root, "fetch", "-q", "origin")
    git(root, "merge", "-q", "--ff-only", "origin/main")
    agent._repos = {
        str(root): {"name": "repo", "root": str(root), "ledger": reading(root), "work_orders": {"orders": []}}
    }


async def test_an_answer_that_lifts_writes_the_entry_alone(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED))})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await me.call("ledger_decide", repo=where, id="TD-190", answer=0)
    assert got["outcome"] == "lifted"
    text = origin_entry(root, 190)
    assert "Blocked by" not in text and 'gate lifted: decision (paul) — by paul; answer "Go"' in text
    assert passes(root) == "shiftlead: person answer TD-190 (session n/a)"
    assert show(root, "docs/ledger/TD-190.md") == text
    assert not (root / "docs" / "user_attention").exists()


def step(words: str = "**Last step:** Deploy it.", log: str = "") -> str:
    return f"\n{words}\n" + (f"\n**Log:**\n{log}\n" if log else "")


STEPPED = f"- {(TODAY - timedelta(days=1)).isoformat()}: gate added: step (paul)"


async def press(me: LocalClient, where: str, tid: str, **kw) -> dict:
    return await me.call("ledger_decide", repo=where, id=tid, **kw)


@pytest.mark.parametrize(
    "kw, line, outcome",
    [
        ({"go": True}, 'gate lifted: decision (paul) — by paul; answer "Go"', "lifted"),
        ({"words": "Hold: not this week"}, 'answered: decision (paul) — by paul; answer "Hold: not this week"',
         "answered"),
        ({"words": "Something of my own"}, 'answered: decision (paul) — by paul; answer "Something of my own"',
         "answered"),
        ({"words": "Not clear: rewrite it — the person could not follow it."},
         "answered: decision (paul) — by paul", "answered"),
    ],
)  # fmt: skip
async def test_each_row_of_the_answers_table(agent, tmp_path, forge, monkeypatch, kw, line, outcome):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED))})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await press(me, where, "TD-190", **kw)
    assert got["outcome"] == outcome
    text = origin_entry(root, 190)
    assert line in text
    assert ("Blocked by" in text) is (outcome != "lifted")
    passes(root)


async def test_lift_the_hold_lifts_and_a_retried_press_writes_nothing_twice(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED)),
                                  191: entry(191, blocked="decision (paul)", body=ask(log=ASKED))})  # fmt: skip
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await press(me, where, "TD-190", lift=True)
        assert got["lifted"] is True
        assert 'answer "Lift the hold"' in origin_entry(root, 190)
        passes(root)
        read_again(agent, root)
        await press(me, where, "TD-191", words="Hold: later")
        landed = head(root)
        # the reading is as before the press, as after a crash that lost it
        got = await press(me, where, "TD-191", words="Hold: later")
    assert got["already"] is True and head(root) == landed


async def test_have_a_session_do_it_writes_the_entry_and_routes_nothing(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="step (paul)", body=step(log=STEPPED), Doer="other")})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await press(me, where, "TD-190", words="have a session do it")
    assert got["outcome"] == "answered"
    assert 'answered: step (paul) — by paul; answer "have a session do it"' in origin_entry(root, 190)
    passes(root)
    assert not agent.person_inbox


@pytest.mark.parametrize("part", [False, True])
async def test_a_last_steps_done_archives_the_entry_unless_a_part_is_open(agent, tmp_path, forge, monkeypatch, part):
    entries = {190: entry(190, blocked="step (paul)", body=step(log=STEPPED))}
    if part:
        entries[191] = entry(191, Part_of="TD-190")
    root = make(tmp_path, forge, entries)
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await press(me, where, "TD-190", words="Done")
    assert got["archived"] is not part
    if part:
        assert "Blocked by" not in origin_entry(root, 190)
    else:
        assert "Resolved" in show(root, "docs/ledger/archive/TD-190.md")
    passes(root)


@pytest.mark.parametrize("day", [None, 9])
async def test_not_yet_on_a_question_a_step_and_a_returned_answer(agent, tmp_path, forge, monkeypatch, day):
    old = (TODAY - timedelta(days=5)).isoformat()
    returned = f'{ASKED}\n- {old}: answered: decision (paul) — by paul; answer "Hold: mine"'
    root = make(tmp_path, forge, {
        190: entry(190, blocked="decision (paul)", body=ask(log=ASKED)),
        191: entry(191, blocked="step (paul)", body=step(log=STEPPED)),
        192: entry(192, blocked="decision (paul)", body=ask(log=returned)),
    })  # fmt: skip
    where = await home(agent, root, monkeypatch)
    until = (TODAY + timedelta(days=day)).isoformat() if day else ""
    back = until or (TODAY + timedelta(days=30)).isoformat()
    async with LocalClient() as me:
        for tid in ("TD-190", "TD-191", "TD-192"):
            got = await press(me, where, tid, words="Not yet", until=until)
            assert got["outcome"] == "waiting"
            passes(root)
            read_again(agent, root)
        for n in (190, 191, 192):
            assert f"**Asks again:** {back}" in origin_entry(root, n)
        assert 'answer "Hold: mine"' in origin_entry(root, 192)  # the answer still stands
        # pressed again for another day, then a day not after today, refused
        again = (TODAY + timedelta(days=40)).isoformat()
        assert (await press(me, where, "TD-190", words="Not yet", until=again))["outcome"] == "waiting"
        read_again(agent, root)
        for bad in (TODAY.isoformat(), "2020-01-01", "soon"):
            with pytest.raises(AgentError, match="a date after today"):
                await press(me, where, "TD-190", words="Not yet", until=bad)
        # an answer pressed while it waits takes the day off
        await press(me, where, "TD-190", go=True)
    assert "Asks again" not in origin_entry(root, 190)


async def test_an_answer_is_refused_after_another_answer_but_taken_after_not_clear(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED))})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", words="Not clear: rewrite it — the person could not follow it.")
        read_again(agent, root)
        got = await press(me, where, "TD-190", words="Not yet")  # Not yet settles the press
        assert got["outcome"] == "waiting"
        read_again(agent, root)
        await press(me, where, "TD-190", words="Hold: mine")
        read_again(agent, root)
        for kw in ({"words": "Not yet"}, {"go": True}):
            with pytest.raises(AgentError, match="already answered"):
                await press(me, where, "TD-190", **kw)


COVERING = dict(body=ask("\n**Covers:** TD-191\n", log=ASKED), blocked="decision (paul)")


async def test_a_covered_part_is_lifted_with_its_question_and_refuses_a_press_of_its_own(
    agent, tmp_path, forge, monkeypatch
):
    root = make(tmp_path, forge, {
        190: entry(190, **COVERING),
        191: entry(191, blocked="decision (paul)", Part_of="TD-190", body=f"\n**Log:**\n{ASKED}\n"),
    })  # fmt: skip
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="covered part of TD-190"):
            await press(me, where, "TD-191", words="Go")
        await press(me, where, "TD-190", words="Hold: mine")  # lifts nothing: the part is untouched
        assert "decision (paul)" in origin_entry(root, 191)
        read_again(agent, root)
    root2 = make(tmp_path / "b", forge, {
        190: entry(190, **COVERING),
        191: entry(191, blocked="decision (paul)", Part_of="TD-190", body=f"\n**Log:**\n{ASKED}\n"),
    })  # fmt: skip
    where = await home(agent, root2, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", lift=True, builds=["TD-191"])
    assert "Blocked by" not in origin_entry(root2, 191) and "Blocked by" not in origin_entry(root2, 190)
    passes(root2)


LIVE_README = README.replace("People: paul", "People: paul\nLive ref: repo@promote/live")
PROMOTE_YML = "promote:\n  run: echo\n  check: echo\n"


def check(n: int, waits: str) -> str:
    return entry(n, blocked=waits, Kind="live-check #5")


async def road(me: LocalClient, where: str, tid: str, road_: str, words: str = "") -> dict:
    return await me.call("ledger_decide", repo=where, id=tid, road=road_, words=words)


def archived(root: Path, n: int) -> str:
    return show(root, f"docs/ledger/archive/TD-{n}.md")


@pytest.mark.parametrize(
    "made",
    [
        dict(),  # pickable
        dict(Kind="live-check #5"),
        dict(blocked="TD-191"),
        dict(blocked="decision (paul)", body=ask(log=ASKED)),
        dict(Owner="paul"),  # the person owns it, with no gate
    ],
)
async def test_done_archives_with_no_board_line_and_no_job(agent, tmp_path, forge, monkeypatch, made):
    root = make(tmp_path, forge, {190: entry(190, **made), 191: entry(191)})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await road(me, where, "TD-190", "done", "not wanted")
        assert got["decided"] == "done — not wanted" and got["told"] == []
        assert "closed by paul — not wanted" in archived(root, 190)
        assert passes(root) == "shiftlead: person done TD-190 (session n/a)"
        assert not (root / "docs" / "user_attention").exists()
        read_again(agent, root)
        landed = head(root)
        with pytest.raises(AgentError, match="nothing was written: TD-190 no longer asks in repo's ledger"):
            await road(me, where, "TD-190", "done")  # pressed again once landed: said, and nothing written twice
    assert head(root) == landed and reading(root)["entries"][0]["id"] == "TD-191"


@pytest.mark.parametrize(
    "made", [dict(), dict(Kind="live-check #5"), dict(blocked="TD-191")], ids=["pickable", "live-check", "blocked"]
)
async def test_back_to_design_writes_the_entry(agent, tmp_path, forge, monkeypatch, made):
    root = make(tmp_path, forge, {190: entry(190, **made), 191: entry(191)})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await road(me, where, "TD-190", "design", "rethink it")
        assert got["decided"] == "back to design — rethink it"
        text = origin_entry(root, 190)
        assert "**Kind:** design-first" in text and "**Owner:** designer" in text
        assert "sent back to design — by paul; rethink it" in text
        assert passes(root) == "shiftlead: person design TD-190 (session n/a)"
        read_again(agent, root)
        landed = head(root)
        got = await road(me, where, "TD-190", "design", "rethink it")
    assert got["already"] is True and head(root) == landed


@pytest.mark.parametrize("road_", ["done", "design"])
async def test_either_road_is_refused_on_a_covered_part(agent, tmp_path, forge, monkeypatch, road_):
    root = make(tmp_path, forge, {
        190: entry(190, **COVERING),
        191: entry(191, blocked="decision (paul)", Part_of="TD-190", body=f"\n**Log:**\n{ASKED}\n"),
    })  # fmt: skip
    where = await home(agent, root, monkeypatch)
    landed = head(root)
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="covered part of TD-190"):
            await road(me, where, "TD-191", road_)
    assert head(root) == landed


@pytest.mark.parametrize("road_", ["done", "design"])
async def test_nothing_is_written_where_a_holder_could_not_be_told(agent, tmp_path, forge, monkeypatch, road_):
    root = make(tmp_path, forge, {190: entry(190)})
    where = await home(agent, root, monkeypatch)

    async def untold(tid: str, tell: str, repo: str = "") -> tuple[list[str], list[str], list[str]]:
        return [], [], ["w: its inbox is full"]

    monkeypatch.setattr(agent, "_tell_holders", untold)
    landed = head(root)
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="nothing was written"):
            await road(me, where, "TD-190", road_)
    assert head(root) == landed


@pytest.mark.parametrize(
    "made",
    [dict(blocked="step (paul)", body=step(log=STEPPED)), dict(blocked="decision (paul)", body=ask(log=ASKED))],
    ids=["step", "decision"],
)
async def test_a_persons_sessions_done_is_refused_on_a_gate(agent, tmp_path, forge, monkeypatch, made):
    root = make(tmp_path, forge, {190: entry(190, **made)})
    landed = head(root)
    refusal = "carries a step" if "step" in made["blocked"] else "waits on the person"
    with pytest.raises(board.Refused, match=refusal):
        board_moved.done(root, "TD-190", "", session="mine")
    assert head(root) == landed


@pytest.mark.parametrize("press_", ["done", "last step", "works"])
async def test_a_live_check_that_waited_is_gated_in_the_presss_one_pull_request(
    agent, tmp_path, forge, monkeypatch, press_
):
    made = {
        "done": dict(),
        "last step": dict(blocked="step (paul)", body=step(log=STEPPED)),
        "works": dict(
            blocked="step (paul)",
            body=step("**Last step:** Look.\n\n**Answers:** Works | Not right: <what>\n\n**Lifts:** Works", STEPPED),
        ),
    }[press_]
    root = make(tmp_path, forge, {190: entry(190, **made), 191: check(191, "TD-190")}, LIVE_README,
                {".shiftlead.yml": PROMOTE_YML})  # fmt: skip
    where = await home(agent, root, monkeypatch)
    before = head(root)
    async with LocalClient() as me:
        if press_ == "done":
            await road(me, where, "TD-190", "done")
        else:
            await press(me, where, "TD-190", words="Done" if press_ == "last step" else "Works")
    assert git(root, "rev-list", "--count", f"{before}..origin/main") == "1"
    waiting = origin_entry(root, 191)
    assert "event (live-td190)" in waiting and "repo@promote/live" in waiting
    passes(root)


@pytest.mark.parametrize("press_", ["done", "last step"])
async def test_the_press_is_refused_with_nothing_told_where_the_ledger_has_no_live_ref(
    agent, tmp_path, forge, monkeypatch, press_
):
    made = dict() if press_ == "done" else dict(blocked="step (paul)", body=step(log=STEPPED))
    root = make(tmp_path, forge, {190: entry(190, **made), 191: check(191, "TD-190")},
                files={".shiftlead.yml": PROMOTE_YML})  # fmt: skip
    where = await home(agent, root, monkeypatch)
    told = []

    async def tell(tid: str, words: str) -> tuple[list[str], list[str], list[str]]:
        told.append(tid)
        return [], [], []

    monkeypatch.setattr(agent, "_tell_holders", tell)
    landed = head(root)
    async with LocalClient() as me:
        with pytest.raises(AgentError, match="Live ref: <repo>@promote/live"):
            if press_ == "done":
                await road(me, where, "TD-190", "done")
            else:
                await press(me, where, "TD-190", words="Done")
    assert head(root) == landed and told == []


def test_an_old_repos_press_writes_the_board_as_before(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190)}, "# Ledger\n\nLedgerboard: 2\n")
    assert board_moved.moved_tree(root) is False


PARTS = {"about": "The build stopped.", "rounds": ["Build, 2026-12-01: it failed"], "open": "one thing",
         "links": [], "full": "Everything the session said.", "recommend": 0, "because": "Go is safest."}  # fmt: skip
ANSWERS = ["Go — the build stage takes it", "Stop — it goes to you"]


def put_question(root: Path, nonce: str = "abc-1", ask_: str = "Do you want it built?") -> dict:
    return board.ask_on_entry(root, "TD-190", "paul", ask_, "unused", ANSWERS, ["Go", "Stop"], nonce=nonce, parts=PARTS)


def test_a_stages_question_is_on_the_entry_with_its_words_and_mark(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190)})
    put_question(root)
    text = origin_entry(root, 190)
    assert "Blocked by:** decision (paul)" in text
    assert "- **In full:** Everything the session said." in text and "**Recommended:** Go is safest." in text
    assert "Go (default) — the build stage takes it" in text
    lines = [ln for ln in text.splitlines() if ln.startswith("- ") and ": " in ln]
    assert lines[-2].endswith("gate added: decision (paul)") and lines[-1].endswith("asked by the stage record: abc-1")
    assert not (root / "docs" / "user_attention").exists()
    landed = head(root)
    assert put_question(root)["already"] is True and head(root) == landed
    # one asked again on a standing gate waits for Not clear, and then holds a mark of its own
    with pytest.raises(board.QuestionRefused, match="asked once at a time"):
        put_question(root, "abc-2")


async def test_a_question_written_again_after_not_clear_has_a_new_mark(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190)})
    put_question(root)
    git(root, "merge", "-q", "--ff-only", "origin/main")
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", words=board.LEDGER_NOT_CLEAR)
    put_question(root, "abc-2", "Do you want this built now?")
    text = origin_entry(root, 190)
    assert "asked again: decision (paul)" in text
    assert text.rstrip().endswith("asked by the stage record: abc-2") and "asked by the stage record: abc-1" in text
    assert "Do you want this built now?" in text


STAGE_ANSWERS = {"Go — the build stage takes it": "carry-on", "Stop — it goes to you": "not-yet"}
STAGE_PARTS = {
    "about": "The build stopped.",
    "rounds": ["Build, 2026-12-01: it failed", "Review, 2026-12-02: changes wanted"],
    "open": "one thing",
    "links": ["Pull request #9", "[Synopsis](https://example.com/s.md)"],
    "full": "The `pytest -q` run **failed** on one test.\n\nIt needs a second look.",
    "recommend": "Go",
    "because": "Go is safest.",
}


def land_stage_question(store: StageStore, ask_: str, context: str = "", parts: dict | None = None) -> str:
    """One question through the stage record's road (`record_intent`, then `land_intent`); its mark's nonce."""
    record = store.record_intent("TD-190", "paul", ask_, context, STAGE_ANSWERS, parts=parts)
    nonce = record["intent"]["nonce"]
    assert not store.land_intent("TD-190").get("gone")
    return nonce


def passes_with_its_mark(root: Path, nonce: str) -> None:
    """The landed commit passes the one verdict, its mark is the Log's last line, and one more word changed in the
    entry's Fix takes review."""
    subject = passes(root)
    assert origin_entry(root, 190).rstrip().endswith(f"asked by the stage record: {nonce}")
    base, now = tree(root, "origin/main~1"), tree(root, "origin/main")
    path = "docs/ledger/TD-190.md"
    assert "**Fix:** fix it." in now[path]
    more = {**now, path: now[path].replace("**Fix:** fix it.", "**Fix:** fix it now.")}
    assert ledgerboard.ledger.person_pr_verdict(base, more, subject)["carve_out"] is False


async def test_every_stage_question_passes_the_verdict_with_its_own_mark(agent, tmp_path, forge, monkeypatch):
    """TD-4104: the question with a stage's parts, the home's own with nothing recommended, and one written again
    after Not clear, each land as a write the one verdict passes, the home's mark included."""
    root = make(tmp_path, forge, {190: entry(190)})
    store = StageStore(root)
    store.ensure_branch()
    store.put_entry(new_record("TD-190", "f", "build"), "entered")
    full = land_stage_question(store, "Do you want it built?", parts=STAGE_PARTS)
    assert "Go (default)" in origin_entry(root, 190) and "**failed**" in origin_entry(root, 190)
    passes_with_its_mark(root, full)

    other = make(tmp_path / "plain", forge, {190: entry(190)})
    plain = StageStore(other)
    plain.ensure_branch()
    plain.put_entry(new_record("TD-190", "f", "build"), "entered")
    own = land_stage_question(plain, "The build stopped twice. What now?", "The build stage lost its session.")
    assert "**Recommended:** None: " in origin_entry(other, 190) and "(default)" not in origin_entry(other, 190)
    passes_with_its_mark(other, own)

    git(root, "merge", "-q", "--ff-only", "origin/main")
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", words=board.LEDGER_NOT_CLEAR)
    again = land_stage_question(store, "Do you want this built now?", parts=STAGE_PARTS)
    text = origin_entry(root, 190)
    assert "asked again: decision (paul)" in text and f"asked by the stage record: {full}" in text
    assert again != full
    passes_with_its_mark(root, again)


def test_the_homes_clear_of_a_moved_question_takes_the_gate_off_and_leaves_what_was_asked(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190)})
    put_question(root)
    board.clear_question(root, "TD-190", "paul", "abc-1")
    text = origin_entry(root, 190)
    assert "Blocked by" not in text
    assert "**Ask:** Do you want it built?" in text  # the record of what was asked stays (§4.4b)


def test_a_record_closes_when_its_entry_was_sent_back_and_one_at_a_build_stage_is_left_alone():
    record = {**new_record("TD-190", "f", "build"), "sent_back": 0}
    assert stage_acts.choose(record, stage_acts.Reading(sent_backs=1)) == stage_acts.Act("reconcile", "sent-back")
    assert stage_acts.choose({**record, "waits": "merging"}, stage_acts.Reading(sent_backs=1)).case != "sent-back"
    # a design entry may rightly be at a build stage: with no new line, nothing closes it
    left = stage_acts.choose({**record, "sent_back": 1}, stage_acts.Reading(sent_backs=1, design=True))
    assert left is None or left.case != "sent-back"


QUESTION = "Ship it on Friday?\n\nThe tests are green."


def test_an_answer_for_a_gone_asker_is_written_on_its_entry_or_an_entry_of_its_own(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190), 191: entry(191, blocked="decision (paul)", body=ask(log=ASKED))})
    question = board_moved.left_question(QUESTION, ["Yes — ship it", "No — wait"])
    got = board_moved.left_answer(root, "paul", question, "Yes", about="TD-190")
    assert got["id"] == "TD-190"
    text = origin_entry(root, 190)
    assert "Blocked by:** decision (paul)" in text and 'answered: decision (paul) — by paul; answer "Yes"' in text
    assert passes(root) == "shiftlead: person left-answer TD-190 (session n/a)"
    # one that asks something else takes an entry of its own, with its Kind, Fix and Done when
    assert board_moved.left_answer(root, "paul", question, "Yes", about="TD-191") == {"needs": "entry"}
    got = board_moved.left_answer(root, "paul", question, "Yes", about="TD-191", tid="TD-192", title="Ship it")
    assert got["id"] == "TD-192"
    text = origin_entry(root, 192)
    assert "**Kind:** build" in text and "**Fix:** Do what the person answered" in text and "**Done when:**" in text
    assert 'answered: decision (paul) — by paul; answer "Yes"' in text
    passes(root)


async def test_make_it_an_entry_files_a_last_step_and_writes_no_board(agent, tmp_path, forge, monkeypatch):
    from sessionorc.models import MailEntry

    root = make(tmp_path, forge, {190: entry(190)})
    await home(agent, root, monkeypatch)

    async def next_id(repo: str = "", count: int = 1, **kw) -> dict:
        return {"reserved": True, "ids": ["TD-300"], "id_take": None}

    monkeypatch.setattr(agent, "rpc_td_next", next_id)
    e = MailEntry(id="m-1", from_="system", to=["person"], at="2026-12-01T00:00:00Z", kind="note",
                  text="Rotate the key by hand. It expires soon.")  # fmt: skip
    agent.person_inbox.append(e)
    got = await agent._board_add_one(Path(root), root / "docs" / "user_attention.md", e.text, "", e.id, None)
    assert got["id"] == "TD-300" and got["dismissed"] == ["m-1"]
    text = origin_entry(root, 300)
    assert "**Last step:** Rotate the key by hand. It expires soon." in text and "step (paul)" in text
    assert not (root / "docs" / "user_attention").exists()
    assert passes(root) == "shiftlead: person new TD-300 (session n/a)"


async def test_the_orphaned_questions_answer_names_the_entry_and_no_board_line(agent, tmp_path, forge, monkeypatch):
    from sessionorc.models import MailEntry

    root = make(tmp_path, forge, {190: entry(190)})
    await home(agent, root, monkeypatch)

    async def orphan_repo(e) -> tuple[str, str]:
        return str(root), ""

    monkeypatch.setattr(agent, "_orphan_repo", orphan_repo)
    monkeypatch.setattr(agent, "_board_root", lambda board: (Path(root), Path(board)))
    e = MailEntry(id="m-2", from_="ao-gone", to=["person"], at="2026-12-01T00:00:00Z", kind="ask", text=QUESTION,
                  about="TD-190", answers=["Yes", "No"])  # fmt: skip
    e.orphaned = {"ref": "TD-190", "name": "gone", "how": "closed", "repo": str(root)}
    agent.person_inbox.append(e)
    got = await agent._answer_orphan_one(e, "Yes", "answered", 0)
    assert got["id"] and got["note"] == "written on TD-190"
    assert "answered: decision (paul)" in origin_entry(root, 190)


async def test_a_question_rewritten_while_it_waits_keeps_its_day(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED))})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", words="Not yet")
    git(root, "merge", "-q", "--ff-only", "origin/main")
    led = lb_ledger.Ledger.open(str(root / "docs" / "ledger"))
    waits = next(ln for ln in origin_entry(root, 190).splitlines() if ln.startswith("**Asks again:**"))
    question = "**Ask:** Ship it now?\n\n**Answers:** Go | Hold: <note>\n\n**Lifts:** Go"
    plan = lb_ledger.plan_ask(led, "TD-190", question, person="paul")
    text = next(iter(plan.changes.values()))
    assert "Ship it now?" in text and waits in text.splitlines()


async def test_a_covered_part_stays_covered_once_the_home_rewrites_the_question(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190)})
    put_question(root)
    git(root, "merge", "-q", "--ff-only", "origin/main")
    text = origin_entry(root, 190).replace("**Lifts:**", "**Covers:** TD-191\n\n**Lifts:**")
    (root / "docs" / "ledger" / "TD-190.md").write_text(text, encoding="utf-8")
    part = entry(191, blocked="decision (paul)", Part_of="TD-190", body=f"\n**Log:**\n{ASKED}\n")
    (root / "docs" / "ledger" / "TD-191.md").write_text(part, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "covers")
    git(root, "push", "-q", "origin", "HEAD:main")
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await press(me, where, "TD-190", words=board.LEDGER_NOT_CLEAR)
    put_question(root, "abc-2", "Do you want this built now?")
    assert "**Covers:** TD-191" in origin_entry(root, 190) and origin_entry(root, 191).strip() == part.strip()


@pytest.mark.parametrize(
    ("need", "team", "drawn"),
    [
        ({"kind": "step", "state": "now", "sentence": "Deploy it."}, "core", True),
        ({"kind": "step", "state": "now", "sentence": "Deploy it."}, "", False),
        ({"kind": "step", "state": "now", "sentence": "Sign in — only you can do this."}, "core", False),
        ({"kind": "step", "state": "returned", "sentence": "Deploy it."}, "core", False),
        ({"kind": "step", "state": "now", "sentence": "Look.", "answers": [{"label": "Works"}]}, "core", False),
        ({"kind": "decision", "state": "now", "sentence": "Ship?"}, "core", False),
    ],
)
def test_have_a_session_do_it_is_drawn_on_a_step_a_team_can_take(need, team, drawn):
    from shiftlead.ui.inbox import _moved_fields

    got = _moved_fields({"moved": True}, need, team, datetime.now(UTC))
    assert got["session_do"] is drawn and got["not_yet"] is True


def test_the_drawn_session_button_and_date_box_send_the_words_and_the_day():
    from shiftlead.ui import app  # noqa: F401 — sets the templates' globals
    from shiftlead.ui.common import templates

    macros = templates.env.get_template("inbox_row.html").module
    row = {"id": "TD-190", "root": "/r", "name": "r", "session_do": True, "not_yet": True, "later": None,
           "tomorrow": "2026-12-02"}  # fmt: skip
    session = str(macros.ledger_session(row, "btn sm answer"))
    assert 'data-words="have a session do it"' in session and ">Have a session do it</button>" in session
    box = str(macros.not_yet(row, "btn sm answer"))
    assert 'data-words="not yet"' in box and 'data-pick="1"' in box and 'min="2026-12-02"' in box


def lines_before(days: int, *lines: str) -> str:
    """Log lines `days` old, as an earlier press left them."""
    day = (TODAY - timedelta(days=days)).isoformat()
    return "\n".join(f"- {day}: {x}" for x in lines)


@pytest.mark.parametrize(
    "age, back, words",
    [
        (31, -1, "Not yet"),  # its day has come: put off a second time
        (25, 5, "Not yet"),  # pressed while it waits: 30 days from this press
        (6, None, "Hold: later"),  # a `returned` answer given again
    ],
    ids=["day-come", "waiting", "returned"],
)
async def test_an_older_line_with_the_same_words_is_replaced(agent, tmp_path, forge, monkeypatch, age, back, words):
    if back is None:
        fields, line = "", f'answered: decision (paul) — by paul; answer "{words}"'
    else:
        day = (TODAY + timedelta(days=back)).isoformat()
        fields = f"\n**Asks again:** {day}\n"
        line = f'kept waiting: decision (paul) — by paul; answer "{words}"; asks again {day}'
    log = f"{lines_before(40, 'gate added: decision (paul)')}\n{lines_before(age, line)}"
    text = entry(190, blocked="decision (paul)", body=ask(log=log))
    if fields:
        text = text.replace("**Status:** Open", f"**Status:** Open\n**Asks again:** {day}")
    root = make(tmp_path, forge, {190: text})
    where = await home(agent, root, monkeypatch)
    landed = head(root)
    async with LocalClient() as me:
        got = await press(me, where, "TD-190", words=words)
    assert not got.get("already") and head(root) != landed
    written = origin_entry(root, 190).rstrip().splitlines()[-1]
    assert written.startswith(f"- {TODAY.isoformat()}: ") and f'answer "{words}"' in written
    if back is not None:
        assert written.endswith(f"asks again {(TODAY + timedelta(days=30)).isoformat()}")
    passes(root)


@pytest.mark.parametrize("words, old", [("", "rethink it"), ("rethink", "rethink it"), ("rethink it", "rethink it")])
async def test_an_earlier_send_back_is_not_this_press(agent, tmp_path, forge, monkeypatch, words, old):
    log = lines_before(25, f"sent back to design — by paul; {old}")
    made = entry(190, blocked="TD-191", Kind="design-first", Owner="designer", body=f"\n**Log:**\n{log}\n")
    root = make(tmp_path, forge, {190: made, 191: entry(191)})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        got = await road(me, where, "TD-190", "design", words)
    assert not got.get("already")
    assert origin_entry(root, 190).count("sent back to design") == 2
    passes(root)


async def test_other_words_the_same_day_send_back_again(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190, blocked="TD-191"), 191: entry(191)})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await road(me, where, "TD-190", "design", "rethink it")
        read_again(agent, root)
        got = await road(me, where, "TD-190", "design", "rethink")  # a start of the first press's words
    assert not got.get("already")
    assert origin_entry(root, 190).count("sent back to design") == 2


@pytest.mark.parametrize("moved, where", [(True, "r's ledger"), (False, "r's board")])
def test_done_and_back_to_design_name_where_their_words_go(moved, where):
    from shiftlead.ui import app  # noqa: F401 — sets the templates' globals
    from shiftlead.ui.common import templates

    macros = templates.env.get_template("queue_row.html").module
    row = {"id": "TD-190", "title": "t", "repo": "r", "page": "pickable", "needs": None, "moved": moved}
    for drawn in (str(macros.controls(row)), str(macros.controls(row, in_menu=True))):
        assert drawn.count(f'data-name="{where.replace(chr(39), "&#39;")}"') == 2
    assert ('data-moved="1"' in str(macros.menu(row))) is moved


# -- a press that finds nothing to answer says so (review of #7082) -----------------------------------------

NOTHING = "nothing was written: {} no longer asks in repo's ledger"


@pytest.mark.parametrize("road_", ["done", "design"])
async def test_a_road_on_an_entry_that_is_not_there_is_refused_by_the_home_and_the_command(
    agent, tmp_path, forge, monkeypatch, capsys, road_
):
    root = make(tmp_path, forge, {190: entry(190)})
    where = await home(agent, root, monkeypatch)
    monkeypatch.setattr(cli, "_td_repo", lambda repo: ("repo", where))
    landed = head(root)
    assert await asyncio.to_thread(cli.main, ["td", road_, "TD-999"]) != 0
    out = capsys.readouterr()
    assert NOTHING.format("TD-999") in out.err + out.out
    assert "sent back to design" not in out.out and "decided line" not in out.out
    assert head(root) == landed


@pytest.mark.parametrize("kw", [{"words": "Hold: wait for me"}, {"go": True}])
async def test_an_answer_to_a_gate_gone_from_origin_is_refused_on_the_page(agent, tmp_path, forge, monkeypatch, kw):
    root = make(tmp_path, forge, {190: entry(190, blocked="decision (paul)", body=ask(log=ASKED))})
    where = await home(agent, root, monkeypatch)
    # the gate comes off on origin after the page was read: the home's reading still offers the press
    (root / "docs" / "ledger" / "TD-190.md").write_text(entry(190, body=ask(log=ASKED)))
    git(root, "commit", "-q", "-am", "the gate comes off elsewhere")
    git(root, "push", "-q", "origin", "main")
    landed = head(root)
    transport = httpx.ASGITransport(app=uiapp.create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as page:
        got = await page.post("/api/person/ledger", json={"repo": where, "id": "TD-190", **kw})
    # a refusal, so the toast and the Queue's held answer read *Not sent* with the person's words kept
    assert got.status_code >= 400 and NOTHING.format("TD-190") in got.json()["detail"]
    assert head(root) == landed


async def test_back_to_design_tried_again_still_names_the_entry_and_no_board(agent, tmp_path, forge, monkeypatch):
    root = make(tmp_path, forge, {190: entry(190)})
    where = await home(agent, root, monkeypatch)
    async with LocalClient() as me:
        await road(me, where, "TD-190", "design", "rethink it")
        got = await road(me, where, "TD-190", "design", "rethink it")  # the reading as before, as after a crash
    assert got["already"] is True and got["moved"] is True and got["decided"] == "back to design — rethink it"


def test_the_homes_own_archive_gates_a_live_check_that_waited_as_a_press_does(tmp_path, forge):
    """TD-3598, §4.4b *An archive gates the live checks that waited*: the writer's gate, once, in the one commit."""
    root = make(tmp_path, forge, {190: entry(190), 191: check(191, "TD-190")}, LIVE_README,
                {".shiftlead.yml": PROMOTE_YML})  # fmt: skip
    before = head(root)
    assert board.archive_entry(root, "TD-190", "its last part merged").get("commit")
    git(root, "fetch", "-q", "origin")
    assert git(root, "rev-list", "--count", f"{before}..origin/main") == "1"
    waiting = origin_entry(root, 191)
    assert "**Blocked by:** event (live-td190)" in waiting and "live-2" not in waiting


def test_the_homes_own_archive_is_refused_where_the_moved_ledger_has_no_live_ref(tmp_path, forge):
    root = make(tmp_path, forge, {190: entry(190), 191: check(191, "TD-190")},
                files={".shiftlead.yml": PROMOTE_YML})  # fmt: skip
    landed = head(root)
    with pytest.raises(board.Refused, match="Live ref: <repo>@promote/live"):
        board.archive_entry(root, "TD-190", "its last part merged")
    assert head(root) == landed
