"""`ao feedback friction` and the host's `said` read (design §4.7 *What misled a session, in its own words*,
§4.3 `said`, TD-4123)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sessionorc import adapters, hosts, link
from sessionorc import friction as lines_of
from sessionorc.adapters import Said
from sessionorc.agent_sorter import write_state
from sessionorc.client import AgentError, LocalClient
from shiftlead import cli, friction
from shiftlead import feedback_report as fr
from shiftlead.adapters.claude_code import ClaudeCodeAdapter

ROOT = Path(__file__).resolve().parents[1]
SINCE, UNTIL = datetime(2026, 12, 24, tzinfo=UTC), datetime(2026, 12, 27, tzinfo=UTC)
AT = "2026-12-25T10:00:00Z"


def said_line(command: str, said: str = "it said so", tool: str = "ao") -> str:
    return f"FRICTION: {tool} | {command} | {said} | what was needed"


def entry(text: str, at: str = AT, kind: str = "assistant", block: str = "text", **kw) -> dict:
    content = {"type": block, "text" if block == "text" else "thinking": text}
    if block == "tool_result":
        content = {"type": "tool_result", "tool_use_id": "t", "content": text}
    return {"type": kind, "timestamp": at, "message": {"role": kind, "content": [content]}, **kw}


def write(config: Path, project: str, conversation: str, *entries: dict) -> Path:
    d = config / "projects" / project
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{conversation}.jsonl"
    p.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return p


def got(config: Path, *args, **kw):
    """What `friction.run` answers over a `said` reply built from `args`: `(conversation, at, text)` each."""
    lines = [{"conversation": c, "at": a, "text": t} for c, a, t in args]
    reply = {"host": "here", "lines": lines, "unread": [], "cut": 0}
    kw = {"since": SINCE, "until": UNTIL, "zone": UTC, "names": fr.Names.of([]), "own": None, "home": "here"} | kw
    return friction.run(lambda method, **_: reply, **kw)


# ── the adapter's read ───────────────────────────────────────────────────────────────────────


@pytest.fixture
def claude(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return ClaudeCodeAdapter(), tmp_path / "claude"


@pytest.mark.unit
def test_said_passes_over_a_file_not_written_since_and_raises_on_one_it_cannot_read(claude):
    ad, config = claude
    assert ad.said("FRICTION:", SINCE, UNTIL) == []  # a home with no conversation
    old = write(config, "-a", "old", entry(said_line("ao old")))
    os.utime(old, (0, SINCE.timestamp() - 60))
    write(config, "-a", "new", entry(said_line("ao new")))
    assert [s.conversation for s in ad.said("FRICTION:", SINCE, UNTIL)] == ["new"]
    (config / "projects" / "-a" / "bad.jsonl").mkdir()  # a file that cannot be read is not no lines
    with pytest.raises(IsADirectoryError):
        ad.said("FRICTION:", SINCE, UNTIL)


# ── a line, its key and the groups ───────────────────────────────────────────────────────────


@pytest.mark.unit
@pytest.mark.parametrize(
    "tool, command, key",
    [
        ("ledger.py", "ledger.py set", "ledger.py set"),
        ("agent-cadence", "agent-cadence run ledger.py set TD-1", "ledger.py set"),
        ("`ao`", "`ao stage end work-pushed`", "ao stage end work-pushed"),
        ("ao", "stage end work-pushed --reason", "ao stage end work-pushed"),
        ("ao", "ao new <seat>", "ao new"),
        ("agent-cadence", "run precheck.py --pr 4", "precheck.py"),
        ("ao", "ao td add --repo", "ao td add"),
        ("The home", "?", ""),
    ],
)
def test_a_lines_key_is_the_command_as_words(tool, command, key):
    assert friction.group_key(tool, command) == key


@pytest.mark.unit
def test_lines_group_by_command_the_keyless_last_and_a_quotation_counts_once(tmp_path):
    rows = [("c1", "2026-12-25T01:00:00Z", said_line("?", "a", "Home"))]
    rows += [(f"c{n}", f"2026-12-25T02:0{n}:00Z", said_line("?", f"x{n}", "Home")) for n in range(2, 5)]
    rows += [
        ("c5", "2026-12-25T03:00:00Z", said_line("ledger.py set", "one", "ledger.py")),
        ("c6", "2026-12-25T03:00:00Z", said_line("agent-cadence run ledger.py set", "two", "ledger.py")),
        ("c7", "2026-12-25T04:00:00Z", said_line("ao msg")),
        ("c8", "2026-12-25T05:00:00Z", said_line("ao msg")),  # the same words: a quotation, counted once
        ("c10", "2026-12-25T05:00:00Z", f"`{said_line('ao msg')}`"),  # and wrapped in backticks
        ("me", AT, said_line("ao own")),
        ("c9", AT, "FRICTION: ao | ao two bars | only"),
        ("c9", AT, "FRICTION: <tool> | <command> | <what it said> | <what you needed to know>"),
    ]
    reply = got(tmp_path, *rows, own="me")
    assert [(g["key"], g["sessions"]) for g in reply["groups"]] == [("ledger.py set", 2), ("ao msg", 1), ("", 4)]
    assert (reply["sessions"], reply["lines"], reply["other"]) == (7, 7, 1)
    assert reply["groups"][1]["lines"] == [
        {"day": "2026-12-25", "tool": "ao", "command": "ao msg", "said": "it said so", "needed": "what was needed"}
    ]
    text = "\n".join(friction.prose(reply))
    assert text.index("no command named") > text.index("ao msg") > text.index("ledger.py set")
    assert "1 line not in the form, not shown" in text and "c5" not in text


@pytest.mark.unit
def test_a_registered_repos_name_comes_out_as_a_placeholder(tmp_path):
    names = fr.Names.of([("zorblax", "repo")])
    reply = got(tmp_path, ("c", AT, said_line("ao status", "zorblax is down")), names=names)
    assert reply["groups"][0]["lines"][0]["said"] == "<repo> is down"


# ── the tools' own words ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def scripts(tmp_path, monkeypatch):
    d = tmp_path / "scripts"
    (d / "ledgerboard").mkdir(parents=True)
    (d / "ledger.py").write_text("x = 1\n")
    (d / "ledgerboard" / "board.py").write_text("y = 1\n")
    monkeypatch.setattr(friction, "pinned_scripts", lambda checkout: d)
    return d


def gathered(pairs, monkeypatch) -> fr.Names:
    monkeypatch.setattr(fr, "gather_pairs", lambda names, ao: pairs)
    return friction.gather_names(cli.build_parser(), checkout=str(ROOT))


@pytest.mark.unit
def test_the_tools_words_come_through_the_names_pass(scripts, monkeypatch):
    held = ["sorter", "witness", "heap", "digest_mod", "start_hooks"]  # words the code holds
    assert not set(held) & friction.parser_words(cli.build_parser())
    pairs = [
        ("ledger", "seat"),
        ("ledger", "repo"),  # a command's word, whatever it names
        ("sorter", "seat"),
        ("sorter", "path"),  # its worktree folder
        ("zzqwerty-lane", "seat"),
        ("witness", "repo"),
        ("heap", "team"),
        ("digest_mod", "host"),
        ("start_hooks", "user"),
        ("promote", "seat"),  # a command's word too
    ]
    names = gathered(pairs, monkeypatch)
    text = "ledger.py set in ledger sorter promote zzqwerty-lane witness heap digest_mod start_hooks"
    assert fr.scrub(text, names) == "ledger.py set in ledger sorter promote <seat> <repo> <team> <host> <user>"
    names = gathered([("witness", "seat"), ("witness", "repo"), ("board", "profile")], monkeypatch)
    assert fr.scrub("witness board", names) == "<repo> board"
    names = gathered([("sorter", "profile"), ("sorter", "path")], monkeypatch)
    assert fr.scrub("sorter", names) == "<profile>"  # a folder's name that is no session's is replaced
    # `ao feedback report`'s own scrub is as it was
    assert fr.scrub("ledger sorter", fr.Names.of([("ledger", "seat"), ("sorter", "seat")])) == "<seat> <seat>"


@pytest.mark.unit
def test_an_unreadable_pinned_tree_or_name_source_prints_nothing_and_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fr, "install_checkout", lambda raw: str(ROOT))
    monkeypatch.setattr(friction.cadence, "is_source", lambda root: False)
    monkeypatch.setattr(friction.cadence, "tree", lambda root: (None, "the fetch failed"))
    monkeypatch.setattr(cli, "call_sync", lambda method, **kw: pytest.fail(f"read {method} with no scrub"))
    assert cli.main(["feedback", "friction", "--since", "2026-12-24"]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "the fetch failed" in out.err

    def refuse(*_a, **_kw):
        raise fr.Refused("ao status --json failed: no host agent")

    monkeypatch.setattr(friction, "pinned_scripts", lambda checkout: tmp_path)
    monkeypatch.setattr(fr, "gather_pairs", refuse)
    assert cli.main(["feedback", "friction", "--since", "2026-12-24"]) == 2
    assert capsys.readouterr().out == ""


@pytest.mark.skipif(shutil.which("agent-cadence") is None, reason="agent-cadence is not on PATH")
def test_check_flags_a_registered_private_repo_and_passes_the_three(tmp_path, monkeypatch, capsys):
    reg = tmp_path / "reg"
    for name in ("shiftlead", "agent-cadence", "ledgerboard", "zorblax-acme"):
        (tmp_path / name).mkdir()
    reg.mkdir()
    (reg / "repos.txt").write_text(
        "".join(f"{tmp_path / n}\n" for n in ("shiftlead", "agent-cadence", "ledgerboard", "zorblax-acme"))
    )
    monkeypatch.setenv("AGENT_CADENCE_REG_DIR", str(reg))
    monkeypatch.setattr(fr, "install_checkout", lambda raw: str(ROOT))
    three = tmp_path / "three.md"
    three.write_text("shiftlead, agent-cadence and ledgerboard said so\n")
    private = tmp_path / "private.md"
    private.write_text("zorblax-acme said so\n")
    assert cli.main(["feedback", "friction", "--check", str(three)]) == 0
    assert cli.main(["feedback", "friction", "--check", str(three), str(private)]) == 1
    assert "zorblax-acme" in capsys.readouterr().out
    assert cli.main(["feedback", "friction", "--check", str(tmp_path / "none")]) == 2


# ── the host's read and the command over it ──────────────────────────────────────────────────


class SaidStub:
    """An adapter whose `said` answers what a test put in it, or raises."""

    name, label, state_source = "saidstub", "Stub", "hook"
    implements = frozenset({"said"})
    lines: tuple = ()
    boom: str = ""
    needles: list = []

    def launch(self, **_):
        return adapters.LaunchSpec(argv=None)

    def classify(self, pane, tail):
        return None

    def profiles(self):
        return []

    def said(self, needle, since, until, profile=""):
        self.needles.append(needle)
        if self.boom:
            raise OSError(self.boom)
        return list(self.lines)


class NoSaid(SaidStub):
    name = "nosaid"
    implements = frozenset()
    said = None  # type: ignore[assignment]


class NodeLink:
    """A node's end of the link for `said`: its entry, or a refusal."""

    closed_why = None

    def __init__(self, host: str, entry: dict | None = None, refuse: str = "") -> None:
        self.host, self.entry, self.refuse, self.sent = host, entry, refuse, []

    async def request(self, method, timeout=None, **params):
        self.sent.append(params)
        if self.refuse:
            raise link.LinkError(self.refuse)
        return {"result": {"host": self.host, "unread": [], "cut": 0, "lines": []} | self.entry, "record": None}

    def close(self, why="closed"):
        pass


@pytest.fixture
def stubs(monkeypatch):
    """Only the two stubs, so no real profile is read."""
    monkeypatch.setattr(adapters, "names", lambda: ["nosaid", "saidstub"])
    real = adapters.get
    stub, none = SaidStub(), NoSaid()
    stub.needles = []
    monkeypatch.setattr(adapters, "get", lambda n: {"saidstub": stub, "nosaid": none}.get(n) or real(n))
    return stub


async def run_command(capsys, *argv) -> tuple[int, dict]:
    code = await asyncio.to_thread(cli.main, ["feedback", "friction", "--since", "2026-12-24", "--json", *argv])
    out = capsys.readouterr().out
    return code, json.loads(out) if out else {}


@pytest.fixture
def no_scrub(monkeypatch):
    monkeypatch.setattr(friction, "gather_names", lambda parser, checkout: fr.Names.of([]))
    monkeypatch.setattr(fr, "install_checkout", lambda raw: str(ROOT))


@pytest.mark.integration
async def test_the_host_gives_the_forms_lines_alone_and_none_of_the_sorters(agent, stubs):
    stubs.lines = (
        Said("a", AT, said_line("ao one")),
        Said("a", AT, "  - `" + said_line("ao two") + "`"),
        Said("a", AT, "they wrote FRICTION: in passing | a | b | c"),
        Said("sorted", AT, said_line("ao sorters")),
        Said("long", AT, said_line("ao long", "y" * 5000)),
    )
    write_state({"conversations": ["sorted"]})
    async with LocalClient(caller="ao-x-1") as session:  # gated by nobody
        reply = await session.call("said", since=AT, until=AT)
        assert await session.call("said", since=AT, until=AT, needle="password") == reply  # ignored
        with pytest.raises(AgentError, match="needs since and until"):
            await session.call("said", since="2026-12-24")
    mine = reply[agent.host]["lines"]
    assert [lines_of.opening(x["text"]) is not None for x in mine] == [True] * 3
    assert {x["conversation"] for x in mine} == {"a", "long"}
    assert max(len(x["text"]) for x in mine) == lines_of.LINE_CHARS
    assert set(stubs.needles) == {"FRICTION:"}


@pytest.mark.integration
async def test_every_line_from_two_profiles_a_gone_directory_and_a_node(agent, tmp_path, monkeypatch, capsys, no_scrub):
    default = tmp_path / "claude"
    other = tmp_path / "other"
    (agent_home := Path(os.environ["SHIFTLEAD_HOME"])).mkdir(exist_ok=True)
    (agent_home / "profiles.yml").write_text(
        f"profiles:\n  one: {{adapter: claude-code}}\n  two: {{adapter: claude-code, config_dir: {other}}}\n"
    )
    (agent_home / "logins.yml").write_text(  # the same two folders, as a switched home names them (§4.2b)
        f"logins:\n  claude-code:one: {{folder: {default}}}\n  claude-code:two: {{folder: {other}}}\n"
        "accounts: {}\nforgotten: {}\n"
    )
    monkeypatch.setattr(adapters, "names", lambda: ["claude-code"])
    write(
        default,
        "-gone-directory",
        "c1",
        entry(said_line("ao first")),
        entry(said_line("ao prompt"), kind="user"),
        entry(said_line("ao result"), kind="user", block="tool_result"),
        entry(said_line("ao thought"), block="thinking"),
        entry(said_line("ao sidechain"), isSidechain=True),
        entry(said_line("ao outside"), at="2026-12-20T10:00:00Z"),
    )
    write(default, "-gone-directory/c1/subagents", "agent-1", entry(said_line("ao subagent")))
    write(other, "-b", "c2", entry(said_line("ao second")))
    monkeypatch.setattr(hosts, "nodes", lambda: {"laptop": {}, "desk": {}})
    node = NodeLink("laptop", {"lines": [{"conversation": "n", "at": AT, "text": said_line("ao node")}], "cut": 2})
    agent._link_muxes.update(laptop=node, desk=NodeLink("desk", refuse="stopped"))
    code, reply = await run_command(capsys)
    assert code == 1  # desk did not answer
    assert sorted(g["key"] for g in reply["groups"]) == ["ao first", "ao node", "ao second"]
    assert reply["cut"] == 2 and reply["sessions"] == 3
    assert [(u["host"], u["failed"], u["home"]) for u in reply["unread"]] == [("desk", True, False)]
    assert node.sent[0]["params"]["since"].startswith("2026-12-2") and node.sent[0]["rpc"] == "said"
    agent._link_muxes["desk"] = NodeLink("desk", {"cut": 3})  # lines cut are no failure: added up, exit 0
    code = await asyncio.to_thread(cli.main, ["feedback", "friction", "--since", "2026-12-24"])
    assert code == 0 and "5 lines cut by the hosts" in capsys.readouterr().out


@pytest.mark.integration
async def test_an_adapter_with_no_said_is_named_and_one_that_raises_fails_the_home(agent, stubs, capsys, no_scrub):
    stubs.lines = (Said("a", AT, said_line("ao one")),)
    code, reply = await run_command(capsys)
    assert code == 0 and [(u["adapter"], u["failed"]) for u in reply["unread"]] == [("nosaid", False)]
    stubs.boom = "permission denied"
    code, reply = await run_command(capsys)
    assert code == 1
    failed = [u for u in reply["unread"] if u["failed"]]
    assert [(u["adapter"], u["home"]) for u in failed] == [("saidstub", True)]
    assert "permission denied" in failed[0]["why"]


@pytest.mark.integration
async def test_a_profile_that_raises_leaves_the_adapters_other_profiles_read(agent, stubs, capsys, no_scrub):
    def said(needle, since, until, profile=""):
        if profile == "broken":
            raise OSError("permission denied")
        return [Said("a", AT, said_line("ao one"))]

    stubs.profiles = lambda: [{"name": "broken"}, {"name": "whole"}]
    stubs.said = said
    code, reply = await run_command(capsys)
    assert code == 1 and [g["key"] for g in reply["groups"]] == ["ao one"]
    failed = [u for u in reply["unread"] if u["failed"]]
    assert [u["adapter"] for u in failed] == ["saidstub"]
    assert failed[0]["why"] == "profile 'broken': OSError: permission denied"


@pytest.mark.integration
async def test_a_record_named_ledger_leaves_the_commands_word_in_keys_and_text(
    agent, stubs, scripts, monkeypatch, capsys
):
    monkeypatch.setattr(fr, "install_checkout", lambda raw: str(ROOT))
    monkeypatch.setattr(fr, "gather_pairs", lambda names, ao: [("ledger", "seat"), ("zorblax", "seat")])
    stubs.lines = (
        Said("a", AT, said_line("ledger.py set", "the ledger refused zorblax", "ledger.py")),
        Said("b", AT, said_line("agent-cadence run ledger.py set", "the ledger again", "ledger.py")),
    )
    code, reply = await run_command(capsys)
    assert code == 0 and [(g["key"], g["sessions"]) for g in reply["groups"]] == [("ledger.py set", 2)]
    assert sorted(x["said"] for x in reply["groups"][0]["lines"]) == ["the ledger again", "the ledger refused <seat>"]


@pytest.mark.unit
def test_past_its_bound_an_entry_keeps_the_newest_and_counts_the_rest():
    rows = [{"text": str(n)} for n in range(10)]
    one = len(json.dumps(rows[0])) + 2
    assert lines_of.bounded(rows, one * 3) == (rows[7:], 7)
    assert lines_of.bounded(rows, one * 100) == (rows, 0)
