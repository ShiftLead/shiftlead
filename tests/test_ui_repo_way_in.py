"""The way to a Repo page from every page (design §4.5a *top bar: Repos ▾*, §4.10 *A Repo page named is a link*,
TD-4128)."""

from __future__ import annotations

import re

import pytest

from sessionorc import hosts
from shiftlead.ui import render as rendermod
from shiftlead.ui.app import templates


@pytest.fixture
def registry(monkeypatch):
    """Two checkouts in the registry, one no team includes, and a second checkout of one of the names."""
    roots = ["/w/zeta", "/w/lone repo", "/w/alpha", "/other/alpha"]
    monkeypatch.setattr(hosts.Host, "repos", lambda self: roots)


def menu(html: str) -> list[tuple[str, str]]:
    part = html[html.index('id="reposmenu"') : html.index("</details>", html.index('id="reposmenu"'))]
    return re.findall(r'<a href="(/repo/[^"]*)">([^<]*)</a>', part)


def draw(name: str, **ctx) -> str:
    return templates.env.get_template(name).render(**ctx)


def test_every_page_lists_every_registered_repo(registry):
    html = draw("base.html", active="Sessions", host="h", popped=False)
    assert menu(html) == [("/repo/alpha", "alpha"), ("/repo/lone%20repo", "lone repo"), ("/repo/zeta", "zeta")]
    tabs = html[html.index('<div class="tabs">') : html.index('<div class="grow">')]
    assert 'id="reposmenu"' in tabs


def test_lit_on_a_repo_page_alone(registry):
    assert '<summary class="tab on"' in draw("base.html", active="Repos", host="h", popped=False)
    assert '<summary class="tab"' in draw("base.html", active="Inbox", host="h", popped=False)


def test_no_registered_repo_says_so(monkeypatch):
    monkeypatch.setattr(hosts.Host, "repos", lambda self: [])
    assert "no repo is registered on this host" in draw("base.html", active="", host="h", popped=False)


@pytest.fixture
def forges():
    before = rendermod._forges
    rendermod.set_forges(
        [
            ("alpha", "o/alpha", "github", "https://github.com/o/alpha"),
            ("zeta", "o/zeta", "github", "https://github.com/o/zeta"),
        ]
    )
    yield
    rendermod.set_forges(before)


def links(text: str, repo: str) -> list[tuple[str, str]]:
    return re.findall(r'<a class="reflink" href="(/repo/[^"]*)"[^>]*>([^<]*)</a>', rendermod.render(text, repo=repo))


@pytest.mark.parametrize(
    ("text", "repo", "want"),
    [
        ("Edit the line on the zeta Repo page.", "alpha", [("/repo/zeta", "zeta Repo page")]),
        ("It is on zeta's Repo page", "alpha", [("/repo/zeta", "zeta&#x27;s Repo page")]),
        ("Open the Repo page of zeta.", "alpha", [("/repo/zeta", "Repo page of zeta")]),
        ("Edit it on the Repo page", "alpha", [("/repo/alpha", "Repo page")]),
        ("Repo page: press the pencil", "alpha", [("/repo/alpha", "Repo page")]),
        ("**On its Repo page**", "zeta", [("/repo/zeta", "Repo page")]),
        # a repo this host does not know is never sent to the text's own
        ("Edit the line on the nosuch Repo page", "alpha", []),
        ("Edit the line on the Repo page of nosuch", "alpha", []),
        ("Edit the line on the Repo page for nosuch.", "alpha", []),
        ("See the Repo page for details", "alpha", []),
        ("Edit it on the zeta Repo page for details", "alpha", [("/repo/zeta", "zeta Repo page")]),
        # a name marked up, quoted or on the line above still names the page
        ("Edit it on the `zeta` Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("on the **zeta** Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("on *zeta*'s Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("on [zeta](https://example.com/z) Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("on the zeta **Repo page**", "alpha", [("/repo/zeta", "Repo page")]),
        ("**the zeta** Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("on the “zeta” Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("Repo page of `zeta`", "alpha", [("/repo/zeta", "Repo page")]),
        ("**Repo page** of zeta", "alpha", [("/repo/zeta", "Repo page")]),
        ('Repo page for "zeta"', "alpha", [("/repo/zeta", "Repo page")]),
        ("Edit it on the zeta\nRepo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("Repo page of\nzeta", "alpha", [("/repo/zeta", "Repo page")]),
        ("on the `nosuch` Repo page", "alpha", []),
        ("on the **nosuch** Repo page", "alpha", []),
        ("Repo page of `nosuch`", "alpha", []),
        ("It is **done.** Repo page: press it", "alpha", [("/repo/alpha", "Repo page")]),
        # an origin path names its repo, known or not, plain or in code; a bracketed name is not read
        ("Edit the line on the o/zeta Repo page", "alpha", [("/repo/zeta", "o/zeta Repo page")]),
        ("the `o/zeta` Repo page", "alpha", [("/repo/zeta", "Repo page")]),
        ("Repo page of o/zeta.", "alpha", [("/repo/zeta", "Repo page of o/zeta")]),
        ("Repo page of `o/zeta`", "alpha", [("/repo/zeta", "Repo page")]),
        ("the nosuch/zeta Repo page", "alpha", []),
        ("the `nosuch/zeta` Repo page", "alpha", []),
        ("Repo page of nosuch/zeta", "alpha", []),
        ("the ~/w/zeta Repo page", "alpha", []),
        ("the `~/w/zeta` Repo page", "alpha", []),
        ("the Repo page of ~/w/zeta", "alpha", []),
        ("the (zeta) Repo page", "alpha", []),
        ("the Repo page of (zeta)", "alpha", []),
        ("Edit it (the Repo page)", "alpha", [("/repo/alpha", "Repo page")]),
        ("Done. (Repo page)", "alpha", [("/repo/alpha", "Repo page")]),
        ("Edit it on the Repo page", "", []),
        ("Edit it on the Repo pages", "alpha", []),
        ("the code says `the Repo page`", "alpha", []),
    ],
)
def test_a_question_that_names_a_repo_page_links_it(forges, text, repo, want):
    assert links(text, repo) == want


def test_no_link_where_links_are_off_or_no_references_are_read(forges):
    assert "<a" not in rendermod.render("the alpha Repo page", links=False, repo="alpha")
    assert "<a" not in rendermod.render("the alpha Repo page")


def test_a_reference_beside_a_repo_page_is_still_a_link(forges):
    html = rendermod.render("alpha#12 and the Repo page, then #13", repo="alpha")
    assert 'href="https://github.com/o/alpha/pull/12"' in html and 'href="/repo/alpha"' in html
    assert 'href="https://github.com/o/alpha/pull/13"' in html


def test_a_long_text_of_namings_draws_in_time_in_its_length(forges, monkeypatch):
    """Only the words near a naming are read for it (§4.10): every word of a text is read a bounded number of times,
    not once for each run of it."""
    read: list[int] = []
    plain = rendermod.plain
    monkeypatch.setattr(rendermod, "plain", lambda t: read.append(len(t)) or plain(t))
    pattern = rendermod._PAGE

    class Counted:
        def finditer(self, line):
            read.append(len(line))
            return pattern.finditer(line)

    monkeypatch.setattr(rendermod, "_PAGE", Counted())
    for text in ("Repo page\n" * 1500, "**x** Repo page " * 1000, "alpha#1 the Repo page " * 700):
        read.clear()
        rendermod.render.cache_clear()
        rendermod.render(text, repo="alpha")
        assert sum(read) < 100 * len(text)


def test_the_phones_focus_has_the_pages_in_its_sheet(registry, tmp_path, monkeypatch):
    """A phone's Focus draws no top bar (§4.5 *Phone layout*): the sheet carries the same names."""
    from test_ui_phone_focus import _between, _page

    sheet = _between(_page(tmp_path, monkeypatch), 'id="fsheet"', 'id="fcardsheet"')
    assert re.findall(r'href="(/repo/[^"]*)"', sheet) == ["/repo/alpha", "/repo/lone%20repo", "/repo/zeta"]


def test_settings_repos_section_links_each_repo(subprocess_agent, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    one = tmp_path / "solo"
    one.mkdir()
    (subprocess_agent.home / "hosts.yml").write_text(f"local:\n  repos_registry: {tmp_path / 'repos'}\n")
    (tmp_path / "repos").write_text(f"{one}\n")
    with TestClient(create_app()) as c:
        page = c.get("/settings").text
    section = page[page.index('id="sec-repos"') :]
    assert '<a class="mono strong" href="/repo/solo"' in section
    assert menu(page) == [("/repo/solo", "solo")]
