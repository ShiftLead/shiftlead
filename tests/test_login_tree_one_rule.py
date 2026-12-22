"""The Tools page and `ao tools` draw a login's words and its place from one rule (design §4.2b *A login's state*,
TD-3428): one reading drawn both ways finds the same groups and the same words."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

from fixture_tools_tree import read

from sessionorc import logins
from shiftlead import cli
from shiftlead.ui import app as app_mod


def _prose_groups(out: str) -> dict[str, list[tuple[str, str]]]:
    """`ao tools`' tree as `{group: [(login name, its line)]}`, a group an account's key or a heading."""
    groups: dict[str, list[tuple[str, str]]] = {}
    head = ""
    for line in out.splitlines():
        if line.startswith("  account "):
            head = line.split()[1]
        elif line.startswith("  ") and line.endswith(":") and not line.startswith("    "):
            head = line.strip().rstrip(":")
        elif line.startswith("    "):
            groups.setdefault(head, []).append((line.split()[0], line))
    return groups


def test_one_reading_drawn_both_ways_finds_the_same_groups_and_words(monkeypatch, capsys):
    now = datetime.now(UTC)
    card = read()["tools"][0]
    for lg in card["logins"]:
        lg["label"] = None
    soon, week = now + timedelta(minutes=5), now + timedelta(days=3)
    card["logins"][1]["till"] = week.isoformat()
    card["logins"].append({**card["logins"][1], "name": "claude-naive", "till": soon.replace(tzinfo=None).isoformat()})
    page = app_mod.login_tree(copy.deepcopy(card), "")
    cli._login_tree_prose(copy.deepcopy(card))
    prose = _prose_groups(capsys.readouterr().out)
    drawn = {a["key"]: a["logins"] for a in page["accounts"]}
    drawn |= {"Not signed in": page["unsigned"], "Signed in, account not named": page["naming"]}
    assert {k: [lg["name"] for lg in v] for k, v in drawn.items() if v} == {
        k: [n for n, _ in v] for k, v in prose.items()
    }
    for k, v in drawn.items():
        for lg, (_, line) in zip(v, prose.get(k, []), strict=True):
            assert line.endswith("  " + lg["said"]), (line, lg["said"])
    said = {lg["name"]: lg["said"] for v in drawn.values() for lg in v}
    assert said["claude-conformance"] == f"limited till {week.astimezone():%a %H:%M}"
    # a reset with no offset reads as UTC on both (TD-3426's reading, now through the one rule)
    local = soon.astimezone()
    assert (
        said["claude-naive"]
        == f"limited till {local:{'%H:%M' if local.date() == now.astimezone().date() else '%a %H:%M'}}"
    )


def test_a_login_state_in_words():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    assert logins.state_said({"state": "limited"}) == "limited"
    assert logins.state_said({"state": "limited", "till": "not a time"}) == "limited"
    assert logins.state_said({"state": "signed_in", "till": now.isoformat()}) == "signed in"
    assert logins.state_said({"state": "odd"}) == "odd"
    # a reset with no offset reads as UTC, as one with `Z` does (`instants.instant`, TD-3426)
    at = f"limited till {now.astimezone():%H:%M}"
    assert logins.state_said({"state": "limited", "till": "2026-12-17T12:00:00"}, now) == at
    assert logins.state_said({"state": "limited", "till": "2026-12-17T12:00:00Z"}, now) == at
    assert logins.state_said({"state": "limited", "till": ""}, now) == "limited"


def test_a_login_not_signed_in_is_never_under_its_account():
    card = {
        "accounts": [{"key": "t:a"}],
        "logins": [
            {"name": "x", "account": "t:a", "state": "not_signed_in"},
            {"name": "y", "account": "t:a", "state": "signed_in"},
            {"name": "z", "account": None, "state": "name_account"},
        ],
    }
    got = logins.tree(card)
    assert [lg["name"] for lg in got["accounts"][0]["logins"]] == ["y"]
    assert [lg["name"] for lg in got["unsigned"]] == ["x"] and [lg["name"] for lg in got["naming"]] == ["z"]
