"""One place decides whether a question is open and one gives a closed one's words (design §4.10 *One place decides
open, and one gives a closed question's words*, TD-3436): every close path, drawn on the Inbox row, the Focus page's
**Inbox**, the **Sent** card and `ao inbox` (with and without `--sent`), reads the same words for the same reader."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import scratch_dir
from fastapi.testclient import TestClient
from test_ui_focus_side_folds import PROBE

from sessionorc import mail
from sessionorc.models import CLOSED_REASONS, MailEntry, entry_open
from shiftlead import cli
from shiftlead.ui import app as uiapp
from shiftlead.ui.common import templates

ASKER, ASKED = "ao-x-asker", "ao-x-asked"
AT = "2026-12-20T10:00:00Z"
FLEET = [{"id": ASKER, "name": "asker"}, {"id": ASKED, "name": "asked"}]

# each close path: what the entry carries, the recipient's words and the sender's
CLOSES = {
    "replied": ({"closed_reason": "replied", "closed_by": "m-r"}, "answered by m-r", "answered by asked"),
    "expired": ({"closed_reason": "expired", "expired_at": AT}, "expired", "expired"),
    "lapsed": ({"closed_reason": "lapsed"},) + ("lapsed · the sender went with its default",) * 2,
    "go_with_it": ({"closed_reason": "go_with_it"},) + ("closed · go with it",) * 2,
    "declined": ({"closed_reason": "declined"},) + ("declined · the sender was told",) * 2,
    "asker_gone": ({"closed_reason": "asker_gone"},) + ("closed · the asker is gone",) * 2,
    "asked_person": (
        {"closed_reason": "asked_person"},
        "closed · the asker took it to the person",
        "passed to the person",
    ),
    "rerouted": (
        {"closed_reason": "rerouted"},
        "closed · routed around a seat that could not answer",
        "routed around",
    ),
    "withdrawn": ({"closed_reason": "withdrawn"}, "withdrawn by asker", "withdrawn"),
    "not_clear": (
        {"closed_reason": "not_clear"},
        "marked Not clear — back to asker",
        "marked Not clear — back to be rewritten",
    ),
    "merged": ({"closed_reason": "merged", "pr": 164},) + ("settled — #164 merged",) * 2,
    "settled": ({"closed_reason": "settled", "about": "TD-221", "settled_by": 164},)
    + ("settled — TD-221 archived (#164)",) * 2,
}


def _entry(name: str) -> dict:
    fields = dict(CLOSES[name][0])
    if name != "expired":
        fields["closed_at"] = AT
    return {
        "id": f"m-{name}",
        "kind": "ask",
        "from": ASKER,
        "from_role": "worker",
        "to": [ASKED],
        "at": AT,
        "read_at": AT,
        "text": "merge it?",
        **fields,
    }


ENTRIES = [_entry(n) for n in CLOSES]
RECIPIENT = {f"m-{n}": CLOSES[n][1] for n in CLOSES}
SENDER = {f"m-{n}": CLOSES[n][2] for n in CLOSES}
REPLY = {"id": "m-r", "kind": "reply", "from": ASKED, "reply_to": "m-replied", "at": AT, "text": "yes"}


def _home(method: str, **kw):
    if method == "list":
        return FLEET
    assert method == "inbox", method
    if kw.get("sent"):
        return {"id": ASKER, "sent": True, "entries": [dict(e) for e in ENTRIES], "unread": 0}
    # the asked session's inbox holds the questions; the asker's holds the reply that closed one
    held = [dict(REPLY)] if kw.get("id") == ASKER or kw == {"hold": True} else [dict(e) for e in ENTRIES]
    return {"id": kw.get("id") or ASKED, "entries": held, "unread": 0, "sends": []}


class _Home:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def call(self, method, **kw):
        return _home(method, **kw) if method in ("list", "inbox") else {}


def _pages(monkeypatch) -> tuple[list[dict], list[dict]]:
    """The Focus page's two reads as the browser gets them: the Inbox panel's and the Sent card's."""
    monkeypatch.setattr(uiapp, "LocalClient", _Home)
    with TestClient(uiapp.create_app()) as c:
        inbox = c.get(f"/api/sessions/{ASKED}/inbox").json()["entries"]
        sent = c.get(f"/api/sessions/{ASKER}/inbox?sent=1").json()["entries"]
    return inbox, sent


# the browser stubs `app.js` loads under are the side folds' probe's own (one copy), up to what it prints
DRAW = (
    PROBE.split("console.log(")[0]
    + r"""
const got = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
console.log(JSON.stringify({
  inbox: Object.fromEntries(got.inbox.map((e) => [e.id, AO.mailEntry(e, "ao-x-asked")])),
  sent: Object.fromEntries(got.sent.map((e) => [e.id, AO.sentEntry(e)])),
}));
"""
)


def test_the_focus_page_draws_the_words_it_is_sent(monkeypatch):
    inbox, sent = _pages(monkeypatch)
    assert {e["id"]: e["closed_words"] for e in inbox} == RECIPIENT
    assert {e["id"]: e["closed_words"] for e in sent} == SENDER
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the Focus page draws these in JavaScript")
    probe, data = scratch_dir() / "closed_words.js", scratch_dir() / "closed_words.json"
    probe.write_text(DRAW)
    data.write_text(json.dumps({"inbox": inbox, "sent": sent}))
    app_js = Path(uiapp.__file__).parent / "static" / "app.js"
    out = subprocess.run([node, str(probe), str(app_js), str(data)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    drawn = json.loads(out.stdout)
    for mid, words in RECIPIENT.items():
        assert f'">{words}</span>' in drawn["inbox"][mid], mid
    for mid, words in SENDER.items():
        assert f'<span class="st">{words}</span>' in drawn["sent"][mid], mid


def test_the_inbox_row_draws_the_recipients_words():
    macro = templates.env.get_template("inbox_row.html").module.state_line
    for e in ENTRIES:
        row = {**e, "from_name": "asker"}
        assert str(macro(row, "asker")).strip() == RECIPIENT[e["id"]], e["id"]
    assert str(macro({"kind": "ask", "from": ASKER})).strip() == "", "an open question has no words"
    assert str(macro({"kind": "note", "from": ASKER, "closed_reason": "aged", "closed_at": AT})).strip() == ""


def _line_of(out: str, mid: str) -> str:
    return next(line for line in out.splitlines() if f"{mid} ·" in line)


def test_ao_inbox_prints_the_recipients_words_and_the_time(monkeypatch, capsys):
    monkeypatch.setenv("SHIFTLEAD_SESSION", ASKED)
    monkeypatch.setattr(cli, "call_sync", _home)
    args = argparse.Namespace(sent=False, counts=False, unread=False, thread=None, old=False, days=None, json=False)
    assert cli.cmd_inbox(args) == 0
    out = capsys.readouterr().out
    for mid, words in RECIPIENT.items():
        assert _line_of(out, mid).endswith(f"· read, {words} {AT}"), _line_of(out, mid)


def test_ao_inbox_sent_prints_the_senders_words(monkeypatch, capsys):
    monkeypatch.setattr(cli, "call_sync", _home)
    cli._sent(argparse.Namespace(unread=False, json=False))
    out = capsys.readouterr().out
    for mid, words in SENDER.items():
        assert _line_of(out, mid).endswith(f"· {words}"), _line_of(out, mid)


def test_every_close_a_question_takes_has_words_and_an_open_one_none():
    notes = {"refs_closed", "aged", "question_closed", "work_off", "done"}  # a director note's (§4.9b)
    assert set(CLOSED_REASONS) - notes <= set(CLOSES)
    for kind in ("ask", "steer"):
        assert entry_open({"kind": kind}) and mail.closed_words({"kind": kind}) is None
    for legacy, words in (({"closed_by": "m-r"}, "answered by m-r"), ({"expired_at": AT}, "expired")):
        assert not entry_open({"kind": "ask", **legacy}), "written before `closed_reason` (§4.10)"
        assert mail.closed_words({"kind": "ask", "from": ASKER, **legacy}) == words
    assert not entry_open({"kind": "note"})
    record = MailEntry.from_dict({**_entry("withdrawn")})
    assert not record.open and not entry_open(record)
    assert mail.closed_words(record) == f"withdrawn by {ASKER}"
