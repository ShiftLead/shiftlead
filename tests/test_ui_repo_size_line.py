"""TD-3676, design §4.5 screen 11 *The size line*: the Repo page's line of the code's size, from the newest run
record of the repo's audits that holds `size`, whichever team's."""

from __future__ import annotations

import asyncio
import html
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
import test_stage_audit_pass as ap
from fastapi import HTTPException
from test_ui_org_plus import APP, PROBE
from test_ui_repo_page import client, fake, reading

from shiftlead import team_show
from shiftlead.ui.repo import size_line

pytestmark = pytest.mark.unit
root, store = ap.root, ap.store


def figures(day: str, now: int = 189155, since: str | None = "0" * 40, tests: int = 282346) -> dict[str, Any]:
    return {
        "since": since,
        "source": {"then": 133777, "now": now, "added": 61968, "removed": 6590},
        "tests": {"then": 0, "now": tests, "added": tests and 1234, "removed": tests and 56},
        "base": "abcdef0123456789" * 2,
        "day": day,
    }


def test_the_line_says_the_figures_and_the_day_they_were_read():
    got = size_line({"size": figures("2026-12-23")})
    assert got == {
        "text": "Source 189,155 lines · 61,968 added and 6,590 removed in 30 days · tests 282,346 · read 12-23",
        "title": "read at abcdef012 · tests 1,234 added and 56 removed in 30 days",
    }


def test_a_repo_younger_than_30_days_reads_since_its_first_commit():
    got = size_line({"size": figures("2026-12-23", since=None)})
    assert got and "6,590 removed since its first commit · tests" in got["text"] and "30 days" not in got["text"]
    assert got["title"].endswith("removed since its first commit")


def test_tests_that_name_no_file_draw_no_tests_figure():
    got = size_line({"size": figures("2026-12-23", tests=0)})
    assert got and "tests" not in got["text"] and "tests" not in got["title"]


def test_no_figures_is_no_line_and_a_read_that_failed_says_so():
    assert size_line({"size": None}) is None
    for got in (None, {"size": None, "error": "origin could not be read"}, {"size": {"day": "2026-12-23"}}):
        line = size_line(got)
        assert line and line["text"] == "the code's size: could not look" and line["title"]


def run(day: str, now: int, started: str) -> dict[str, Any]:
    return {"started_at": started, "holder": "s-1", "base": "b", "size": figures(day, now)}


def test_the_newest_of_two_teams_records_is_the_one_read(root: Path, store):
    store.put_audit("grind", "code-audit", run("2026-12-23", 111, "2026-12-23T01:00:00Z"))
    store.put_audit("ui", "code-audit", run("2026-12-21", 222, "2026-12-24T01:00:00Z"))  # a later run, older figures
    store.put_audit("ui", "docs-audit", {"started_at": "2026-12-25T01:00:00Z", "holder": "s-2", "base": "b"})
    assert team_show.repo_size(root.name, [root])["size"]["source"]["now"] == 111
    store.put_audit("ui", "code-audit", run("2026-12-24", 333, "2026-12-20T01:00:00Z"))
    assert team_show.repo_size(root.name, [root])["size"]["source"]["now"] == 333


def test_a_repo_with_no_record_no_checkout_or_no_origin_has_none(root: Path, store, tmp_path: Path):
    store.put_audit("grind", "docs-audit", {"started_at": "2026-12-25T01:00:00Z", "holder": "s", "base": "b"})
    assert team_show.repo_size(root.name, [root]) == {"size": None}
    assert team_show.repo_size("elsewhere", [root]) == {"size": None}
    bare = tmp_path / "local"
    ap.git(tmp_path, "init", "-q", "-b", "main", str(bare))
    assert team_show.repo_size("local", [bare]) == {"size": None}


def test_an_origin_that_cannot_be_read_is_an_error_and_not_none(root: Path, tmp_path: Path):
    ap.git(root, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    got = team_show.repo_size(root.name, [root])
    assert got["size"] is None and "origin" in got["error"]


def page(monkeypatch, tmp_path: Path, reply: dict[str, Any], query: str = "") -> str:
    at = str(tmp_path / "samscrape")
    Fake = fake({at: reading(at)}, [])
    call = Fake.call

    async def sized(self, method, **kw):
        return reply if method == "repo_size" else await call(self, method, **kw)

    Fake.call = sized
    got = client(monkeypatch, tmp_path, Fake).get(f"/repo/samscrape{query}")
    assert got.status_code == 200
    return got.text


def drawn(html: str) -> str:
    found = re.findall(r'<div class="sizeline meta" id="sizeline"[^>]*>(.*?)</div>', html)
    assert len(found) == 1, found
    return re.sub(r"<[^>]+>", "", found[0])


@pytest.mark.parametrize("how", ["refused", "slow"])
def test_a_home_that_refuses_or_is_slow_costs_the_line_and_never_the_page(tmp_path, monkeypatch, how):
    at = str(tmp_path / "samscrape")
    Fake = fake({at: reading(at)}, [])
    call = Fake.call

    async def broken(self, method, **kw):
        if method != "repo_size":
            return await call(self, method, **kw)
        if how == "refused":
            raise HTTPException(502, "no such call")
        await asyncio.sleep(30)  # past the page's own bound, far short of the test's patience
        return {"size": figures("2026-12-23")}

    Fake.call = broken
    before = time.monotonic()
    got = client(monkeypatch, tmp_path, Fake).get("/repo/samscrape")
    assert got.status_code == 200 and html.unescape(drawn(got.text)) == "the code's size: could not look"
    assert time.monotonic() - before < 15


def test_the_line_stands_in_the_repos_line_and_comes_again_with_the_lists(tmp_path, monkeypatch):
    html = page(monkeypatch, tmp_path, {"size": figures("2026-12-23")})
    assert drawn(html).startswith("Source 189,155 lines · ") and drawn(html).endswith(" · read 12-23")
    assert '<span class="szlast">read 12-23</span>' in html, "the day never breaks at its hyphen"
    line = html[html.index('<div class="rline') : html.index('<div id="repolists">')]
    assert line.index("rsum") < line.index('id="sizeline"'), "under the repo's line and its facet"
    assert drawn(page(monkeypatch, tmp_path, {"size": figures("2026-12-23")}, "?part=1")).startswith("Source")


def test_the_page_draws_no_line_where_no_record_has_figures(tmp_path, monkeypatch):
    html = page(monkeypatch, tmp_path, {"size": None})
    assert drawn(html) == "" and 'id="sizeline" hidden' in html


def test_the_sessions_page_has_no_size_line(tmp_path, monkeypatch):
    at = str(tmp_path / "samscrape")
    assert 'id="sizeline"' not in client(monkeypatch, tmp_path, fake({at: reading(at)}, [])).get("/").text


# a delta on the Org's stream carries no size line: the page's own goes to the repo's redrawn line
CARRY = r"""
const rline = '<div class="rline" data-key="repo:r" data-repo="r"></div>';
const t2 = document.createElement("template"); t2.innerHTML = rline; const before = t2.content.firstElementChild;
groups.appendChild(before);
before.appendChild(new El("div", { id: "sizeline", class: "sizeline" })).textContent = "Source 1 lines";
AO.orgSyncGroups([{ kind: "repo", key: "repo:r", team: "", html: rline }], true);
const after = groups.querySelector(".rline");
console.log(JSON.stringify({ redrawn: after !== before,
  lines: groups.querySelectorAll(".sizeline").map((e) => e.textContent), inside: !!after.querySelector(".sizeline") }));
"""


def test_a_live_redraw_of_the_repos_line_keeps_the_size_line(tmp_path: Path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the rule is JavaScript, and nothing else runs it")
    probe = tmp_path / "carry.js"
    probe.write_text(PROBE + CARRY)
    ran = subprocess.run([node, str(probe), str(APP)], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    last = json.loads(ran.stdout.strip().splitlines()[-1])
    assert last == {"redrawn": True, "lines": ["Source 1 lines"], "inside": True}


def test_the_line_wraps_where_quiet_text_is_cut_to_one_line():
    """A narrow window ends a `.meta` line in an ellipsis, which would cut the day the figures were read."""
    css = (APP.parent / "app.css").read_text()
    assert ".repopage .sizeline.meta { white-space: normal;" in css
