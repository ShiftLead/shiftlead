"""TD-4849 (design §4.5 *Responsiveness*, *What a late groups message costs a page*, item 3): a team's Repo facet is a
part of its own, `facet`, beside `summary`, which holds an empty place for it. What the server sends is read on the
app's own events run, with its own templates; what the page draws of it is run under node over the fake DOM of
`test_ui_parts_put`, loaded with the markup the templates print."""

from __future__ import annotations

import copy
import json
import pathlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import test_ui_events_sent
import test_ui_waiting_wiring
from test_ui_drawn_sums import LOAD_PROBE, join, loaded, run, seeded, two
from test_ui_events_sent import Home, sent
from test_ui_waiting_wiring import member, reading

from shiftlead.ui import fanout as fan_mod

pytestmark = pytest.mark.unit


# -- what the server sends ---------------------------------------------------------------------------------------


@pytest.fixture
async def home(monkeypatch, tmp_path):
    """Two teams of one repo: `grind` holds a claim, `db` holds none."""
    long_ago = (datetime.now(UTC) - timedelta(days=2, hours=12)).isoformat().replace("+00:00", "Z")
    for module in (test_ui_events_sent, test_ui_waiting_wiring):
        monkeypatch.setattr(module, "NOW", long_ago)
    h = Home(monkeypatch, tmp_path, member("d1", str(tmp_path / "samscrape"), team="db", state="working"))
    try:
        yield h
    finally:
        h.stop()


async def made_by(h: Home, page, change) -> dict[str, set[str]]:
    """Each item's key and the parts of it one making sends after `change`."""
    sent(page)
    await change()
    await h.on(fan_mod.HEADS_DELTA_EVERY)
    got = [e for e in sent(page) if "groups" in e]
    assert got, "no making was sent"
    parts: dict[str, set[str]] = {}
    for e in got:
        for g in e["groups"]:
            parts.setdefault(g["key"], set()).update({"html", "summary", "facet"} & set(g))
    return parts


def ledger_moved(h: Home, **by: Any):
    async def change() -> None:
        r = copy.deepcopy(reading(h.root))
        r["ledger"] = {**r["ledger"], **by}
        await h.push({"event": "repos", "root": h.root, "repo": r})

    return change


async def test_a_ledger_figure_sends_the_repos_line_and_each_facet_and_a_claim_the_summary_alone(home):
    page = await home.join()
    await home.quiet()
    line = "repo:samscrape"
    got = await made_by(home, page, ledger_moved(home, by_priority={"high": 3}))
    assert got[line] == {"html"}
    assert got["team:grind"] == {"facet"} and got["team:db"] == {"facet"}

    async def unclaimed() -> None:
        await home.delta(home.g1, progress=[])

    got = await made_by(home, page, unclaimed)
    assert "summary" in got["team:grind"] and "facet" not in got["team:grind"]


async def test_pickable_entries_waiting_send_the_summary_of_a_team_with_nothing_claimed(home):
    page = await home.join()
    await home.quiet()
    got = await made_by(home, page, ledger_moved(home, by_kind={"pickable": 9}))
    assert got["team:db"] == {"summary", "facet"} and got["team:grind"] == {"facet"}


# -- what the load prints ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/repo/samscrape"], ids=["sessions", "repo"])
def test_the_load_prints_the_facet_in_the_summarys_place(tmp_path, monkeypatch, path):
    with seeded(monkeypatch, tmp_path) as c:
        page = c.get(path).text
    assert "data-slot" not in page
    top = page[page.index('<section class="tgroup"') :]
    assert top.index('class="tsum"') < top.index('class="facet frepo"') < top.index('class="facet fmotion"')


# -- the page ----------------------------------------------------------------------------------------------------


def after(tmp_path: pathlib.Path, move, repo: str = "", picks: dict[str, str] | None = None) -> dict[str, Any]:
    """The page once loaded, joined, `move`d and sent the next making: what came and went since the join."""
    w, p = two()
    load = loaded(w, repo=repo)
    steps = [*join(p), "keep"]
    p.steps, p.now = [], 1.0
    move(w)
    p.make()
    probe = LOAD_PROBE
    if picks:
        probe = probe.replace("getItem: () => null", f"getItem: (k) => ({json.dumps(picks)})[k] ?? null")
        assert probe != LOAD_PROBE
    with pytest.MonkeyPatch.context() as m:
        m.setattr("test_ui_drawn_sums.LOAD_PROBE", probe)
        (got,) = run(tmp_path, load, [*steps, *p.steps, "look"], repo)
    got["sent"] = {k for msg in p.steps for g in msg.get("groups") or () if g.get("key") == "team:t" for k in g}
    return got


def found(node: list[Any], cls: str) -> list[list[Any]]:
    """The elements of a serialised page with `cls` (the probe's `ser`: the classes third, the children last)."""
    mine = [node] if cls in node[2] else []
    return mine + [f for c in node[-1] if isinstance(c, list) for f in found(c, cls)]


def test_a_facet_alone_leaves_the_rest_of_the_summary_the_same_elements(tmp_path):
    got = after(tmp_path, lambda w: w.teams["t"].update(facet="9"))
    assert "facet" in got["sent"] and "summary" not in got["sent"]
    assert "tsum" not in got["came"] and "facet.fmotion" not in got["came"] + got["gone"]
    assert "facet.frepo" in got["came"] and got["gone"].count("facet.frepo") == 1
    assert '["v", "9"]' in json.dumps(got["page"])


def test_a_summary_alone_keeps_the_drawn_facet_the_same_element(tmp_path):
    got = after(tmp_path, lambda w: w.teams["t"].update(summary="9"))
    assert "summary" in got["sent"] and "facet" not in got["sent"]
    assert "tsum" in got["came"] and "facet.frepo" not in got["came"] + got["gone"]
    first = found(got["page"][0], "tsum")[0]
    assert [sorted(c[2]) for c in first[-1]] == [["facet", "frepo"], ["facet", "fmotion"]]


def test_both_together_draw_both(tmp_path):
    got = after(tmp_path, lambda w: w.teams["t"].update(summary="9", facet="9"))
    assert {"tsum", "facet.frepo", "facet.fmotion"} <= set(got["came"])


def test_a_summary_that_stops_drawing_the_facet_loses_it_and_one_that_starts_gains_it(tmp_path):
    got = after(tmp_path, lambda w: w.teams["t"].update(hasfacet=False))
    assert len(found(got["page"][0], "frepo")) == 1  # the other team's alone
    w, p = two()
    w.teams["t"]["hasfacet"] = False
    load = loaded(w)
    steps = join(p)
    p.steps, p.now = [], 1.0
    w.teams["t"]["hasfacet"] = True
    p.make()
    (drawn,) = run(tmp_path, load, [*steps, *p.steps, "look"])
    assert len(found(drawn["page"][0], "frepo")) == 2


def test_the_facet_put_in_shows_this_browsers_picks(tmp_path):
    picks = {"ao.led:t": json.dumps("week"), "ao.win": json.dumps("month")}
    got = after(tmp_path, lambda w: w.teams["t"].update(facet="9"), picks=picks)
    (new,) = [f for f in found(got["page"][0], "frepo") if ["v", "9"] in f[3]]
    shown = [next(v for k, v in c[3] if k in ("lv", "wv")) for c in new[-1] if c[2] != ["fig"] and not c[4]]
    assert shown == ["week", "month"]


def test_a_repo_page_holds_its_facets_as_the_summarys_children_and_no_empty_place(tmp_path):
    got = after(tmp_path, lambda w: w.teams["t"].update(facet="9"), repo="r")
    sums = found(got["page"][0], "tsum")
    assert len(sums) == 2 and all([sorted(c[2]) for c in s[-1]][0] == ["facet", "frepo"] for s in sums)
