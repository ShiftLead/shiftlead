"""What a session is told follows its repo (design §4.4b, TD-3623): every passage on writing to the person is in one
table, a moved repo's text and an old one's, and a launch, a refusal and a wrap-up take the text for their repo."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from test_brief_holds import park_ticks
from test_mail import _mk

from sessionorc import brief as brief_mod
from sessionorc import mail, person_words
from sessionorc.client import AgentError, LocalClient
from sessionorc.ledger import checkout_moved
from sessionorc.ledgerboard import ledger as writer
from sessionorc.models import WRAPUP_PROMPT
from shiftlead import cli, repoconfig, stage_start
from shiftlead.ui.app import REOPEN_AND_PUSH, reopen_prompt

PACKAGE = Path(repoconfig.__file__).parent
BRIEFS = sorted(PACKAGE.joinpath("briefs").rglob("*.md")) + [PACKAGE / "skill.md"]
# what no text outside the table names (TD-3623's *Done when*)
OUTSIDE = re.compile(r"board_edit\.py|\bao board\b|board `(?:decide|act)`|`(?:decide|act)` (?:item|line)")
# what no text a moved repo's session is told names: a way to write a question or a step on the board. A note
# (`add --kind fyi`) is what its board still keeps
WRITES = re.compile(
    r"board_edit\.py (?!add --kind fyi)|\bao board (?:edit|decide)\b"
    r"|board `(?:decide|act)`|`(?:decide|act)` (?:item|line)"
    r"|(?:goes|put it) on the board \("
)
ROLES = ["grinder", "designer", "manager", "techlead", "hunter", "sweeper", "auditor", "fact-checker", "reviewer"]


def _repo(tmp_path: Path, major: int, *, board: bool = True) -> Path:
    (tmp_path / "docs/ledger").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs/ledger/README.md").write_text(f"# Ledger\n\nLedgerboard: {major}\n")
    if board:
        (tmp_path / "docs/user_attention").mkdir(exist_ok=True)
        (tmp_path / "docs/user_attention/README.md").write_text("# Board\n\nLedgerboard: 3\n")
    return tmp_path


def _mechanics() -> str:
    return "\n".join(v for k, v in vars(stage_start).items() if k.isupper() and isinstance(v, str)) + "\n".join(
        stage_start.FACTS.values()
    )


def test_no_brief_or_mechanics_text_names_the_boards_writers_outside_the_table():
    for path in [*BRIEFS, Path(stage_start.__file__)]:
        assert not OUTSIDE.findall(path.read_text(encoding="utf-8")), path.name


def test_every_passage_is_used_and_every_slot_is_one():
    held = "".join(p.read_text(encoding="utf-8") for p in BRIEFS) + _mechanics() + REOPEN_AND_PUSH
    assert {name for name, _ in person_words.named(held)} == set(person_words.PASSAGES)
    for slot in person_words.SLOTS:
        assert brief_mod.PLACEHOLDER_RE.fullmatch(slot) and slot in repoconfig.LAYOUT_SLOTS, slot


@pytest.mark.parametrize("text", [*(p.read_text(encoding="utf-8") for p in BRIEFS), _mechanics()])
def test_a_moved_repos_text_names_no_way_to_write_on_the_board(text):
    assert not WRITES.findall(person_words.fill(text, True))


def test_a_moved_repos_passages_name_no_way_to_write_on_the_board():
    for name, texts in person_words.PASSAGES.items():
        assert not WRITES.findall(texts["moved"]), name


# a command a text writes out, with its flags; a bare `ledger.py ask` names the verb alone
COMMAND = re.compile(r"`(?:agent-cadence run )?ledger\.py ([a-z][a-z-]* [^`]*--[^`]*)`")


def test_every_command_a_moved_repo_is_told_parses_with_the_writer():
    commands = {c for texts in person_words.PASSAGES.values() for c in COMMAND.findall(texts["moved"])}
    assert {c.split()[0] for c in commands} >= {"ask", "step", "new", "found", "applied", "archive"}
    for command in sorted(commands):
        cmd, *args = shlex.split(re.sub(r"<[^<>]*>", "x", command.replace("<n>", "1")))
        try:
            writer._write_parser(cmd).parse_args(args)
        except SystemExit:
            pytest.fail(f"the writer refuses: ledger.py {command}")


@pytest.mark.parametrize("name", ["waitsperson", "outlive"])
def test_the_new_entry_commands_a_moved_repo_is_told_file_on_a_moved_ledger(tmp_path, capsys, name):
    # the parser takes a `new` the writer then refuses for a missing Priority, Fix or Done when
    (led := _repo(tmp_path, 4) / "docs/ledger").joinpath("README.md").write_text("Ledgerboard: 4\nPeople: paul\n")
    (words := tmp_path / "words").write_text("Why it is here.\n")
    (question := tmp_path / "question").write_text(
        "**Ask:** Keep it?\n\n**Answers:** Keep — a | Drop — b\n\n**Lifts:** Keep\n"
    )
    commands = [c for c in COMMAND.findall(person_words.PASSAGES[name]["moved"]) if c.startswith("new ")]
    assert {flag for c in commands for flag in ("--question", "--last-step") if f"{flag} " in c} == {
        "--question",
        "--last-step",
    }
    for n, command in enumerate(commands, 1):
        command = command.replace("TD-n", f"TD-{n}").replace("--question <file>", f"--question {question}")
        command = re.sub(r"<[^<>]*>", str(words), command.replace("<priority>", "Low"))
        cmd, *args = shlex.split(command)
        assert writer.main([cmd, "--ledger", str(led), *args]) == 0, capsys.readouterr()


@pytest.mark.parametrize("role", ["grinder", "designer"])
def test_a_moved_repos_brief_sends_nobody_to_read_an_answer_off_the_board(tmp_path, role):
    board = re.compile(r"decided (?:board )?lines?|\bon a line\b|close the line")
    old, moved = (
        repoconfig.resolve_role(repoconfig.load(_repo(tmp_path / str(n), n)), role, {}).compose(["free-pick"])[0]
        for n in (2, 4)
    )
    assert board.search(old) and not board.search(moved)


def test_a_moved_repos_director_brief_counts_its_answer_as_its_own():
    """TD-3622: the filled brief that says to answer with `ao decide` must not also say no answer is the director's."""
    brief = Path(repoconfig.__file__).parent / "briefs" / "director.md"
    text = person_words.fill(brief.read_text(encoding="utf-8"), True)
    rule = next(line for line in text.splitlines() if line.startswith("- Change nothing:"))
    assert "`ao decide`" in rule and "or such a merge or answer" in rule
    assert "no answer being yours" not in text


def test_a_moved_repos_lifted_answer_is_read_from_its_gate_lifted_line():
    moved = person_words.passage("recheck", True)
    assert "`gate lifted: decision (paul)`" in moved and "`answered:" not in moved


@pytest.mark.parametrize("role", ROLES)
def test_a_composed_brief_follows_its_repo(tmp_path, role):
    old = repoconfig.resolve_role(repoconfig.load(_repo(tmp_path / "old", 2)), role, {})
    moved = repoconfig.resolve_role(repoconfig.load(_repo(tmp_path / "moved", 4)), role, {})
    before, made = old.compose(["free-pick"])
    after, made_moved = moved.compose(["free-pick"])
    for text, how in ((before, made), (after, made_moved)):
        assert not person_words.named(text)
        assert brief_mod.fill(how, merged=False)[0] == text, "a replay keeps its text"
    assert not WRITES.findall(after)
    base = Path(made["base"]).read_text(encoding="utf-8")
    for name, _slot in person_words.named(base):
        said = person_words.PASSAGES[name]["old"].split("{")[0]
        assert said in before, name


def test_a_moved_repo_with_no_board_is_told_so(tmp_path):
    cfg = repoconfig.load(_repo(tmp_path, 4, board=False))
    assert repoconfig.layout(cfg)["{board}"] == "no board: this repo keeps none"
    old = repoconfig.load(_repo(tmp_path / "old", 2, board=False))
    assert repoconfig.layout(old)["{board}"] == "docs/user_attention.md"


def test_a_live_checks_mechanics_in_a_moved_repo_name_the_look_on_the_entry():
    work = stage_start.Work(entry="TD-1", live_check=True)
    stage = {"name": "Build", "does": "build", "work-pushed": "merge"}
    told = stage_start.told(stage, "build", work, adds_review=False)
    moved, old = person_words.fill(told, True), person_words.fill(told, False)
    assert "ledger.py step TD-n --last-step" in moved and "--look" in moved and "board_edit" not in moved
    assert "the board's `decide` item is `board_edit.py add`" in old


def test_ao_skill_says_both_the_moved_repos_first():
    text = cli.skill_text()
    assert not person_words.named(text)
    assert text.index("`Ledgerboard: 4`") < text.index("Refused as full: the board.")


def test_the_checkouts_move_is_read_from_its_ledger(tmp_path):
    assert checkout_moved(_repo(tmp_path / "moved", 4)) is True
    assert checkout_moved(_repo(tmp_path / "old", 2)) is False
    (tmp_path / "bare").mkdir()
    assert checkout_moved(tmp_path / "bare") is False
    assert checkout_moved(tmp_path / "gone") is None


def test_reopen_and_push_is_said_in_the_words_of_the_records_repo(tmp_path):
    """TD-3623 (design §4.4b *What a session is told follows its repo*): a moved repo's prompt names no board file,
    an old repo's is told what it was told before, and another host's record is told both."""
    led = tmp_path / "docs" / "ledger"
    led.mkdir(parents=True)
    rec = {"repo": str(tmp_path), "dir": str(tmp_path)}
    (led / "README.md").write_text("Ledgerboard: 4\n")
    moved = reopen_prompt(rec)
    assert "user_attention" not in moved and "Log" in moved
    both = reopen_prompt({**rec, "host": "elsewhere"})
    assert "Log" in both and "docs/user_attention.md" in both
    (led / "README.md").write_text("Ledgerboard: 3\n")
    assert reopen_prompt(rec).endswith("say so on docs/user_attention.md.")


_ASK = "a question on the entry it is about, `ledger.py ask`"
_OLD = "write the line on user_attention.md"
# (major, keeps a board, told of a full question inbox, of a full FYI one, in the wrap-up prompt)
CASES = [
    (2, True, _OLD, _OLD, "and user_attention.md"),
    (4, True, _ASK, "board_edit.py add --kind fyi", "a step on its"),
    (4, False, _ASK, "a line in the entry's Log", "a step on its"),
]


@pytest.mark.parametrize(("major", "board", "question", "fyi", "wrap"), CASES)
async def test_the_host_agents_words_follow_the_sessions_repo(
    agent, tmp_path, monkeypatch, major, board, question, fyi, wrap
):
    await park_ticks(agent)
    async with LocalClient() as person:
        w = await _mk(person, tmp_path)("w", unattended=True)
        record = agent.sessions[w]
        _repo(Path(record.repo or record.dir), major, board=board)
        monkeypatch.setattr(mail, "PERSON_INBOX_DEPTH", 0)
        monkeypatch.setattr(mail, "PERSON_FYI_DEPTH", 0)
        async with LocalClient(caller=w) as c:
            with pytest.raises(AgentError) as asked:
                await c.call("msg", to="person", text="a?", kind="ask")
            with pytest.raises(AgentError) as told:
                await c.call("msg", to="person", text="fyi")
        assert question in str(asked.value) and fyi in str(told.value)
        wrapped = agent._wrapup_for(record)
        assert wrap in wrapped and ("user_attention" in wrapped) == (major == 2)
        assert (wrapped == WRAPUP_PROMPT) == (major == 2)
        await person.call("send", id=w, text=WRAPUP_PROMPT, wrapup=True)
        assert record.sends[-1].text == wrapped
        await person.call("kill", id=w)


def test_a_repo_nobody_can_read_is_told_both_roads():
    both = person_words.wrapup(None)
    assert "a step on its entry" in both and "user_attention.md" in both
    for question in (True, False):
        words = person_words.full_inbox(None, question=question)
        assert "Ledgerboard: 4" in words and "user_attention.md" in words
