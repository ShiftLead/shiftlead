"""§4.5 *Page loads*: *Each fixed text once a page* (TD-3294, built by TD-3298): a rendered page carries no help
paragraph's first sentence in any attribute — each control carries `data-tip="<key>"`, `helps.js` the sentences —
but the joined titles `help_whole` writes (`test_help.WHOLE`). Read on the seeded home of `test_ui_page_bytes` (the
Queue, the Sessions page, the Repo page, Settings and a card's page) and, for the Focus, on a live host agent."""

from __future__ import annotations

import html as htmlmod
import re

import pytest
from test_help import WHOLE
from test_ui_page_bytes import _client

ATTR = re.compile(r'\s([\w:-]+)="([^"]*)"')


def stray_sentences(page: str) -> list[tuple[str, str, str]]:
    """`(key, attribute, value)` for each attribute that carries a first sentence where no joined title may."""
    from shiftlead.ui.help import BY_KEY, first_sentence

    whole = {k for _, k in WHOLE}
    sentences = {k: first_sentence(k) for k in BY_KEY}
    out = []
    for name, raw in ATTR.findall(page):
        value = htmlmod.unescape(raw)
        for key, s in sentences.items():
            if s in value and not (name == "title" and key in whole):
                out.append((key, name, value[:120]))
    return out


@pytest.mark.parametrize("path", ["/", "/repo/samscrape", "/queue", "/settings", "/card/samscrape%23TD-1001"])
def test_a_seeded_page_carries_each_help_sentence_by_key(tmp_path, monkeypatch, path):
    page = _client(tmp_path, monkeypatch).get(path)
    assert page.status_code == 200
    assert 'data-tip="' in page.text and "/static/helps.js?v=" in page.text
    assert stray_sentences(page.text) == []


@pytest.mark.integration
def test_the_focus_carries_each_help_sentence_by_key(subprocess_agent, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    with TestClient(create_app()) as c:
        r = c.post("/shell", data={"dir": str(tmp_path), "name": "tipsh"}, follow_redirects=False)
        sid = r.headers["location"].rsplit("/", 1)[-1]
        for _ in range(60):
            if next(x for x in c.get("/api/sessions").json() if x["id"] == sid)["state"] == "idle":
                break
            time.sleep(0.1)
        page = c.get(f"/focus/{sid}").text
        c.post(f"/api/sessions/{sid}/kill")
    assert 'data-tip="kill"' in page or 'data-tip="close"' in page
    assert stray_sentences(page) == []
