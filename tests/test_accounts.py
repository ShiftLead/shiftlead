"""The accounts: what each project is (design §4.9f *The accounts*, TD-3634)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import park_ticks

from sessionorc import accounts, brief, hosts
from sessionorc import settings as settings_mod
from sessionorc.agent_common import RpcError
from sessionorc.agent_tick import TickMixin
from shiftlead import repoconfig

pytestmark = pytest.mark.unit

README = """# Shop

[![ci](https://x/badge.svg)](https://x) ![cover](c.png)

| part | what |
|------|------|
| a    | b    |

<p align="center">logo</p>

Sells **things** to [people](https://x/people) who
ask for them.

A second paragraph.
"""


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def checkout(tmp_path: Path, name: str, files: dict[str, str]) -> str:
    """A clone of a bare origin holding `files` on its default branch."""
    seed, origin, root = tmp_path / f"{name}-seed", tmp_path / f"{name}.git", tmp_path / name
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    for path, text in files.items():
        (seed / path).write_text(text, encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "--allow-empty", "-m", "seed")
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(root))
    return str(root)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (README, "Sells things to people who ask for them."),
        ("Shop\n====\n\nBuys low.\n", "Buys low."),
        ("---\ntitle: x\n---\n<!-- a note -->\n\n> quoted\n\n- a list\n\n```\ncode here\n```\n\nRuns it.", "Runs it."),
        # a list, table or quote ends a paragraph with no blank line before it (TD-3634)
        ("Does three things:\n- one\n- two\n", "Does three things:"),
        ("Does two things:\n1. one\n2. two\n", "Does two things:"),
        ("Parts:\n| a | b |\n|---|---|\n| 1 | 2 |\n", "Parts:"),
        ("Parts:\na | b\n---|---\n1 | 2\n", "Parts:"),
        ("Prose here.\n> quoted\nand on\n", "Prose here."),
        ("Prose here.\n<table><tr><td>cell</td></tr></table>\n", "Prose here."),
        # an inline tag opens a sentence; what is indented under a list is the list's (TD-3634)
        ("<b>Shop</b> sells things.\n\nSecond.\n", "Shop sells things."),
        ('<a href="x">Shop</a> sells things.\n', "Shop sells things."),
        ("<br>\n\nSecond.\n", "Second."),
        ("- item\n\n  continued\nand on\n\nReal prose.\n", "Real prose."),
        ("1. item\n\n   continued\n\n   - nested\n\n   more\n\nReal prose.\n", "Real prose."),
        ("- item\n\n## Next\n\n  Real prose.\n", "Real prose."),
        ("- item\n\nReal prose.\n", "Real prose."),
        ("Founded in\n1986. Still here.\n", "Founded in 1986. Still here."),
        # links are read as their words, whatever they hold
        ("See <https://x.y/a> for it.", "See https://x.y/a for it."),
        ("<https://x.y> is where it lives.", "https://x.y is where it lives."),
        ("Write to <a@b.example>.", "Write to a@b.example."),
        ("Read the [guide](https://en.wikipedia.org/wiki/Foo_(bar)) first.", "Read the guide first."),
        ("![shot](s_(1).png) Draws it.", "Draws it."),
        ("# Only a heading\n\n![badge](b.svg)\n", ""),
        ("", ""),
    ],
)
def test_the_readmes_first_paragraph_of_prose(text, want):
    assert accounts.readme_paragraph(text) == want


@pytest.mark.parametrize(
    "text",
    [
        "'Prose.\\n\\nhead\\n-- ' + ('|' + ' ' * 14) * 8 + '| ends the options'",  # a padded table row
        "'[' * 100_000 + '\\n\\nProse.'",
        "'![' * 100_000 + '\\n\\nProse.'",
    ],
)
def test_no_readme_can_hold_the_host_agent(text):
    """`re` holds the GIL while it backtracks, so a pattern that runs for minutes stops every session."""
    code = f"from sessionorc import accounts; accounts.readme_paragraph({text})"
    subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=20, check=True)


@pytest.mark.parametrize("unread", [".shiftlead.yml", "README.md"])
def test_a_file_that_is_listed_and_not_read_keeps_the_last_line(tmp_path, monkeypatch, unread):
    root = checkout(tmp_path, "shop", {".shiftlead.yml": "ledger: docs/ledger\n", "README.md": README})
    real = accounts.ledger_mod.git_io

    def failing(*args, **kwargs):
        ls, read = real(*args, **kwargs)
        return ls, lambda path: None if path == unread else read(path)

    monkeypatch.setattr(accounts.ledger_mod, "git_io", failing)
    assert accounts.repo_about(root) is None


def test_each_source_wins_over_the_next_and_is_read_at_origins_default_branch(tmp_path):
    root = checkout(tmp_path, "shop", {".shiftlead.yml": "about: The yml's line\n", "README.md": README})
    Path(root, ".shiftlead.yml").write_text("about: not merged\n", encoding="utf-8")
    Path(root, "README.md").write_text("Not merged either.\n", encoding="utf-8")
    assert accounts.repo_about(root) == "The yml's line"
    readings = {root: {"about_repo": accounts.repo_about(root)}}
    doc = {"repos": {"shop": {"about": "The person's line"}}}
    assert accounts.repo_accounts([root], readings, doc)[0]["about"] == "The person's line"
    # emptied, the repo's own stands again
    assert accounts.repo_accounts([root], readings, {})[0]["about"] == "The yml's line"


def test_this_repo_says_what_it_is_in_its_own_yml():
    """TD-4045: without `about:` ShiftLead's line is its README's naming note."""
    root = Path(__file__).resolve().parents[1]
    about = repoconfig.load_text((root / ".shiftlead.yml").read_text(encoding="utf-8"), root).about
    assert about.startswith("A self-hosted web dashboard")
    assert settings_mod.clip_about(about) == about


def test_the_readme_stands_in_and_a_repo_with_neither_has_its_name_alone(tmp_path):
    with_readme = checkout(tmp_path, "docs", {".shiftlead.yml": "ledger: docs/ledger\n", "README.md": README})
    bare = checkout(tmp_path, "empty", {})
    assert accounts.repo_about(with_readme) == "Sells things to people who ask for them."
    assert accounts.repo_about(bare) == ""
    got = accounts.repo_accounts([bare], {bare: {"about_repo": ""}}, {})[0]
    assert got["repo"] == "empty" and got["about"] == "" and got["entries"] == []


def test_a_checkout_with_no_origin_is_read_from_its_working_tree(tmp_path):
    Path(tmp_path, "README.md").write_text("A local thing.\n", encoding="utf-8")
    assert accounts.repo_about(tmp_path) == "A local thing."


@pytest.mark.parametrize("value", ["[a, b]", "7", "{x: y}", ""])
def test_an_about_that_is_no_string_is_refused_by_name(tmp_path, value):
    with pytest.raises(ValueError, match="`about` must be a line of text"):
        repoconfig.load_text(f"about: {value}\n", tmp_path)


def test_the_cut_at_300_characters(tmp_path):
    long = "word " * 100
    cfg = repoconfig.load_text(f"about: {long}\n", tmp_path)
    assert len(cfg.about) == 300 and cfg.about.endswith("…")
    assert settings_mod.repos({"repos": {"r": {"about": long}}})["r"]["about"] == cfg.about
    with pytest.raises(ValueError, match="at most 300"):
        settings_mod.parse_repo({"about": long})
    root = checkout(tmp_path, "long", {"README.md": long})
    assert accounts.repo_about(root) == cfg.about


def test_open_entries_are_titled_in_rank_order_and_cut_at_300():
    entries = [{"id": f"TD-{n}", "title": f"entry {n}", "key": f"{1000 - n:04d}"} for n in range(1, 303)]
    got = accounts.repo_accounts(["/x/r"], {"/x/r": {"ledger": {"entries": entries}}}, {})[0]
    assert len(got["entries"]) == 300 and got["more"] == 2
    assert got["entries"][0] == {"id": "TD-302", "title": "entry 302"}


def test_the_teams_are_the_switched_ones_and_the_definitions_and_personal_is_listed():
    doc = {"teams": {"grind": {"repo": "r"}, "moved": {"repo": "other"}}}
    got = accounts.repo_accounts(["/x/r"], {}, doc, defined={"r": ["night", "moved"]})
    assert got[0]["teams"] == ["grind", "night"]
    assert got[-1] == {"repo": "Personal", "root": "", "about": accounts.PERSONAL_ABOUT, "teams": [],
                       "entries": [], "more": 0}  # fmt: skip


def test_the_org_block_carries_the_description_and_teams_and_no_title(tmp_path):
    root = "/x/r"
    settings_mod.save({"teams": {"grind": {"repo": "r"}}})
    from sessionorc import store

    store.RepoStore().save(
        {root: {"about_repo": "Sells {things}", "ledger": {"entries": [{"id": "TD-1", "title": "a secret title"}]}}}
    )
    got = brief.org_block({}, [root], defined={"r": ["night"]})
    assert "- r: /x/r — Sells (things) [teams: grind, night]" in got
    assert "secret title" not in got and "TD-1" not in got
    filled = brief.org_block({"r": "Shop"}, [root])
    assert "- r: /x/r (project Shop) — Sells (things) [teams: grind]" in filled


def test_the_repo_reading_takes_the_line_and_keeps_it_between_due_passes(tmp_path):
    root = checkout(tmp_path, "shop", {"README.md": "Sells things.\n"})
    out = TickMixin._read_repos([root], {}, {root})
    assert out[root]["about_repo"] == "Sells things."
    kept = TickMixin._read_repos([root], {root: {**out[root], "about_repo": "as last read"}}, set())
    assert kept[root]["about_repo"] == "as last read"


async def test_the_persons_line_is_written_emptied_and_served_and_a_session_is_refused(agent, tmp_path, monkeypatch):
    root = str(tmp_path / "shop")
    Path(root).mkdir()
    here = hosts.local_host()
    monkeypatch.setattr(type(here), "repos", lambda self: [root], raising=False)
    await park_ticks(agent)  # a tick re-reads the repos and rewrites or drops the reading planted here
    agent._repos = {root: {"name": "shop", "root": root, "about_repo": "The repo's own"}}

    with pytest.raises(RpcError, match="cannot change a repo's description"):
        await agent.rpc_repo_about(repo="shop", about="x", caller="ao-shop-worker")
    assert not settings_mod.repos(settings_mod.load())

    await agent.rpc_repo_about(repo="shop", about="  Mine,\n and short ")
    assert settings_mod.repos(settings_mod.load())["shop"] == {"about": "Mine, and short"}
    view = agent._repo_view(root)
    assert view["about"] == view["about_own"] == "Mine, and short"

    await agent.rpc_repo_about(repo="shop", about="")
    assert "repos" not in settings_mod.load()
    view = agent._repo_view(root)
    assert view["about"] == "The repo's own" and view["about_own"] == ""

    with pytest.raises(RpcError, match="at most 300"):
        await agent.rpc_repo_about(repo="shop", about="x" * 301)
    with pytest.raises(RpcError, match="not a registered checkout"):
        await agent.rpc_repo_about(repo="other", about="x")
    with pytest.raises(RpcError, match="unknown key about"):
        await agent.rpc_set_settings(repos={"shop": {"about": "x"}})

    settings_mod.settings_file().write_text("repos: [unclosed\n", encoding="utf-8")
    with pytest.raises(RpcError, match="cannot be read"):
        await agent.rpc_repo_about(repo="shop", about="y")
    assert settings_mod.settings_file().read_text(encoding="utf-8") == "repos: [unclosed\n"


@pytest.mark.parametrize(("about", "own", "shown"), [("A line", "A line", "A line"), ("", "", "No description yet")])
def test_the_repo_page_draws_the_line_and_its_press(tmp_path, monkeypatch, about, own, shown):
    from test_ui_repo_page import client, fake, reading

    root = str(tmp_path / "samscrape")
    sent: list[tuple[str, dict]] = []
    base = fake({root: {**reading(root), "about": about, "about_own": own}}, [])

    class Recording(base):
        async def call(self, method, **kw):
            if method == "repo_about":
                sent.append((method, kw))
                return {}
            return await super().call(method, **kw)

    c = client(monkeypatch, tmp_path, Recording)
    for path in ("/repo/samscrape", "/repo/samscrape?part=1"):
        html = c.get(path).text
        line = html[html.index('id="repoabout"') :]
        assert shown in line[: line.index("data-about-edit")] and f'data-own="{own}"' in line
    assert c.post("/api/repos/samscrape/about", json={"about": "new"}).status_code == 200
    assert sent == [("repo_about", {"repo": "samscrape", "about": "new"})]
