"""The Settings page as design §4.5 screen 16 draws it (TD-2894, built by TD-2903): two bands, *Set here* then *Read
from files*, each section under a section head; the section index in the rail and as a phone's chips; Repos as one
table with the swept column and each checkout's `.shiftlead.yml` folded under its row; and *What moves*' three states —
Usage and *trust a reading for* on a switched host, Profiles and Sweep's **profile** off one, no Teams past the
cut-over — with *trust a reading for* in the Tools page's head on a switched host."""

import html
import re

import pytest
from fixture_tools_tree import read
from jinja2 import ChainableUndefined

from shiftlead.ui import app as app_mod

pytestmark = pytest.mark.unit

REPOS = [
    {
        "name": "alpha",
        "path": "/src/alpha",
        "file": "/src/alpha/.shiftlead.yml",
        "promote": True,
        "auto": True,
        "pull": True,
        "pull_reading": "current",
        "sync": True,
        "sync_reading": "no sync PR",
        "rows": [
            {"key": "ledger", "value": "docs/ledger (directory)", "default": True},
            {"key": "roles", "value": "designer, grinder", "default": False},
            {"key": "teams", "value": "ao-grind", "default": False},
            {"key": "settle", "value": "none", "default": True},
        ],
    },
    {
        "name": "beta",
        "path": "/src/beta",
        "file": "/src/beta/.shiftlead.yml",
        "promote": False,
        "auto": False,
        "pull": False,
        "pull_reading": "",
        "sync": False,
        "sync_reading": "off",
        "rows": [{"key": "roles", "value": "none", "default": True}],
    },
]
SWEEP = {
    "read": True,
    "on": True,
    "every": "",
    "every_default": "7d",
    "profile": "",
    "profiles": ["grind"],
    "lines": [
        {"name": "alpha", "on": True, "what": "no team · swept 3 d ago"},
        {"name": "beta", "on": False, "what": "off"},
    ],
}


def render(**ctx):
    page = (
        app_mod.templates.env.overlay(undefined=ChainableUndefined)
        .get_template("settings.html")
        .render(repos=REPOS, sweep=SWEEP, **ctx)
    )
    return html.unescape(page)


def index(page: str, where: str) -> list[str]:
    """The section index's names, in order: the rail's (`railsecs`) or the phone's chips (`setchips`)."""
    block = page[page.index(f'class="{where}"') :]
    block = block[: block.index("</nav>")] if where == "setchips" else block[: block.index("</div></div>") + 12]
    return re.findall(r'data-sec="sec-[a-z]+">([^<]+)</a>', block)


def heads(page: str) -> list[str]:
    return re.findall(r'<section class="isec" id="sec-([a-z]+)"', page)


def test_before_the_switch_the_two_bands_hold_every_section_and_the_index_lists_them():
    page = render(usage_moved=False, cut_over=False, usage_cards=[])
    want = ["usage", "prices", "teams", "repos", "sweep", "you", "hosts", "profiles", "org", "settingsfile"]
    assert heads(page) == want
    here, files = page.index(">Set here</h2>"), page.index(">Read from files</h2>")
    assert here < page.index('id="sec-usage"') < page.index('id="sec-you"') < files < page.index('id="sec-hosts"')
    names = ["Usage", "Prices", "Teams", "Repos", "Sweep", "You", "Hosts", "Profiles", "Org", "Settings file"]
    assert index(page, "railsecs") == names and index(page, "setchips") == names
    # the rail's index sits under its Settings link, the current page
    rail = page[page.index('class="setrail"') :]
    assert rail.index('aria-current="page">Settings</a>') < rail.index('class="railsecs"') < rail.index(">Tools</a>")
    assert 'id="setmaxage"' in page and 'name="sweep_profile"' in page
    # Prices is the weights card under its own head, with by seat →
    prices = page[page.index('id="sec-prices"') : page.index('id="sec-teams"')]
    assert 'id="setweights"' in prices and "by seat →" in prices and ">weights<" not in prices


def test_on_a_switched_host_usage_and_profiles_move_and_sweep_draws_no_profile():
    page = render(usage_moved=True, cut_over=False, usage_cards=[])
    assert "usage" not in heads(page) and "profiles" not in heads(page)
    assert 'id="setmaxage"' not in page and 'name="sweep_profile"' not in page
    assert index(page, "railsecs")[:2] == ["Prices", "Teams"] and "Profiles" not in index(page, "setchips")
    assert "sweep" in heads(page) and 'name="sweep_every"' in page  # **on** and **every** stay


def test_a_switched_host_draws_no_usage_whatever_the_cards_hold():
    """TD-3214 (§4.5 screen 16 *What moves*): an account seen only on a node is a row of the Tools page's *Kept
    reserves*, so a switched host draws no Usage section and lists none in its index, whatever is handed to it."""
    card = {"account": "claude-code:node", "badge": "on a node", "rows": [], "metered": False, "mixed": ""}
    page = render(usage_moved=True, cut_over=False, usage_cards=[card])
    assert "usage" not in heads(page) and 'data-account="claude-code:node"' not in page
    assert "Usage" not in index(page, "railsecs") and "Usage" not in index(page, "setchips")
    assert "when it reports" not in page and "keep their reserves beside their gauges" not in page


def test_past_the_cut_over_no_teams_section_is_drawn():
    page = render(usage_moved=False, cut_over=True, usage_cards=[])
    assert "teams" not in heads(page) and "Teams" not in index(page, "railsecs")
    assert "org" in heads(page)


def test_repos_is_one_table_with_the_swept_column_and_each_files_values_folded_under_its_row():
    page = render(usage_moved=False, cut_over=False, usage_cards=[])
    table = page[page.index('class="card setrepos swept"') : page.index('id="sec-sweep"')]
    head = table[: table.index('class="setrepo"')]
    cols = re.findall(r'role="columnheader">([A-Za-z ]+)', head)
    assert cols == ["Checkout", "Promote auto", "Pull", "Sync", "Swept"]
    rows = table.split('<div class="setrepo" role="row"')[1:]
    assert [re.search(r'data-repo="(\w+)"', r).group(1) for r in rows] == ["alpha", "beta"]
    alpha, beta = rows
    # a switch in each column, its own words under it; the swept switch moved here from the Sweep card
    assert 'class="setauto"' in alpha and 'class="setpull"' in alpha and 'class="setsync"' in alpha
    assert 'class="setsweep" aria-label="sweep alpha" checked' in alpha and "no team · swept 3 d ago" in alpha
    assert 'class="setsweep" aria-label="sweep beta">' in beta
    assert "setsweepline" not in page[page.index('id="sec-sweep"') :]
    assert "setauto" not in beta and ".shiftlead.yml at main's head carries no promote: block" in beta
    # the checkout's values folded under its row, headed by the file and Open file's foot
    fold = alpha[alpha.index('<details class="setfold"') :]
    assert "sets roles, teams · 2 at their default" in fold and "/src/alpha/.shiftlead.yml" in fold
    assert "<dt>roles</dt>" in fold and "sets nothing here · 1 at their default" in beta


def test_a_card_set_here_is_filled_and_a_files_values_sit_flat():
    page = render(usage_moved=False, cut_over=False, usage_cards=[], profile_cards=[{"name": "grind", "rows": []}])
    files = page[page.index(">Read from files</h2>") :]
    assert 'class="card pad setcard"' not in files.replace('class="card pad setcard setsuites"', "")
    assert files.count('class="setflat setcard"') >= 3
    assert 'class="note setdirty" role="status" hidden' in page  # *n changes not saved*, shown by the card's settle


def test_the_tools_head_draws_trust_a_reading_for_on_a_switched_host(monkeypatch):
    from fastapi.testclient import TestClient

    got = read()

    async def call(m, **p):
        if m == "tools":
            return got
        if m == "settings":
            return {"usage": {"max_age": "2h"}}
        return {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        page = c.get("/tools").text
    head = page[page.index('<header class="sethead">') : page.index("</header>")]
    assert 'id="toolsmaxage" name="max_age" value="2h"' in head and "trust a reading for" in head
    assert 'id="toolsmaxsaid"' in page


def test_the_tools_head_has_no_trust_a_reading_for_before_the_switch(monkeypatch):
    from fastapi.testclient import TestClient

    got = {**read(), "switched": False}

    async def call(m, **p):
        return got if m == "tools" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        page = c.get("/tools").text
    assert 'id="toolsmaxage"' not in page
