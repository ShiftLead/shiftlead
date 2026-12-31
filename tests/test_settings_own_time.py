"""The Settings page asks the home only for what it shows (design §4.5 *The Settings page's own time*, TD-4780)."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from test_ui_entry import client, fake

from sessionorc import director_work, reports
from sessionorc.client import AgentError
from shiftlead import org as orgmod
from shiftlead import prefs
from shiftlead.ui import rows

pytestmark = pytest.mark.unit

READS = ("settings", "usage", "host", "repos", "gate", "tools", "personal_read")


def _world(tmp_path):
    """Two checkouts on the roster, a team on the first and a director, as `org.yml` defines them."""
    home = tmp_path / "home"
    home.mkdir()
    repos = [tmp_path / "alpha", tmp_path / "beta"]
    for r in repos:
        r.mkdir()
    roster = tmp_path / "repos.txt"
    roster.write_text("".join(f"{r}\n" for r in repos))
    (home / "hosts.yml").write_text(f"local:\n  name: kmaster\n  local: true\n  repos_registry: {roster}\n")
    doc = {
        "projects": {"sam": {"repos": {"alpha": {"kmaster": str(repos[0])}}}},
        "teams": {"sam-grind": {"repo": "alpha", "manager": {"name": "manager-sam"}, "members": []}},
        "director": {"profile": "grind"},
    }
    (home / "org.yml").write_text(yaml.safe_dump(doc))
    return [str(r) for r in repos]


def _readings(alpha: str, beta: str) -> dict:
    day = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    grant = [{"delegate": orgmod.DIRECTOR_NAME, "person": "paul", "scopes": ["ledger"]}]
    pr = {"number": 3, "title": "a fix", "url": "https://github.com/o/alpha/pull/3", "state": "open", "created": day}
    big = {"id": "TD-001", "title": "x" * 50, "priority": "Low"}

    def reading(root: str) -> dict:
        board = {"root": root, "swept": {"at": day}, "items": [{"key": "a", "text": "an item"}], "carried": [big]}
        return {
            "name": root.rsplit("/", 1)[1],
            "root": root,
            "remote": f"https://github.com/o/{root.rsplit('/', 1)[1]}",
            "at": day,
            "ledger": {"entries": [big], "needs": [big], "recent": [big]},
            "prs": {"open": [], "recent": [pr], "at": day},
            "completed": [big],
            "boards": {"boards": [board], "at": day},
            "synopses": {"TD-001": "words"},
            "pr_orders": {"orders": [big]},
            "work_orders": {"orders": [big], "at": day},
            "seams": {"serve": day},
        }

    a, b = reading(alpha), reading(beta)
    a["ledger"].update(moved=True, delegates=grant)  # a grant on its ledger (§4.4b)
    a["prs"]["open"] = [pr]
    a["sync"] = {"7": {"verdict": "merged", "at": day}}
    a["balance"] = {"sam-grind": {"since": day, "crossed": [{"line": "prs", "value": 9, "limit": 8}]}}
    b["boards"]["boards"][0]["delegates"] = grant  # a grant on a board; and no sync pull request
    return {alpha: a, beta: b}


def _settings(cut_over: bool) -> dict:
    return {
        "cut_over": cut_over,
        "teams": {"sam-grind": {"balance": {"prs": 8}}},
        "sweep": {"on": True, "off": [], "every": "3d", "profile": ""},
        "director": {"level": "conservative", "groom": "7d"},
    }


def _served(readings: dict, omit: list | tuple) -> dict:
    """The `repos` RPC's answer: each checkout's reading without what `omit` names (`rpc_repos`)."""
    return {root: reports.omitted(v, omit) for root, v in readings.items()}


def _fleet(alpha: str) -> list[dict]:
    day = datetime.now(UTC).isoformat()
    base = {"repo": alpha, "dir": alpha, "state": "idle", "unattended": True, "team": "sam-grind", "created": day}
    return [
        {**base, "id": "s1", "name": "grinder-1", "profile": "p1", "state": "working"},
        {**base, "id": "s2", "name": "sweep-1", "profile": "p1", "seat": {"trigger": "swept", "by": "settings"}},
        {**base, "id": "s3", "name": "boss", "profile": "p2", "seat": {"trigger": "prompt"}, "team": "director"},
        {**base, "id": "s4", "name": "gone", "profile": "p2", "state": "exited", "superseded_by": "s5"},
        {**base, "id": "s6", "name": "built", "seat": {"trigger": "prompt"}, "builtin": True},
        {**base, "id": "s7", "name": "counted", "seat": {"trigger": "swept"}, "seat_count": {"swept": True}},
    ]


def _fake(log: list, readings: dict, settings: dict, fleet: list, *, cut: bool = True):
    """A home that logs each call, serves `repos` without what `omit` names (`cut`), else whole."""

    class Fake(fake(fleet)):
        async def call(self, method, **kw):
            log.append((method, kw))
            if method == "repos":
                return _served(readings, kw.get("omit") or []) if cut else readings
            if method == "settings":
                return settings
            if method == "list":
                return fleet
            return await super().call(method, **kw)

    return Fake


@pytest.fixture(autouse=True)
def _no_layers(monkeypatch):
    monkeypatch.setattr(prefs, "listing", lambda roots=None: [prefs.Layer("package", prefs.PACKAGE, True)])


@pytest.mark.parametrize("cut_over", [True, False])
def test_the_page_drawn_from_the_cut_reading_is_the_page_drawn_from_the_whole_one(tmp_path, monkeypatch, cut_over):
    alpha, beta = _world(tmp_path)
    readings, pages = _readings(alpha, beta), []
    for cut in (False, True):
        c = client(monkeypatch, tmp_path, _fake([], readings, _settings(cut_over), _fleet(alpha), cut=cut))
        r = c.get("/settings")
        assert r.status_code == 200
        pages.append(re.sub(r' data-asked="[^"]*"', "", re.sub(r"\b\d+[smhd] ago", "N ago", r.text)))
    assert pages[0] == pages[1]
    page = pages[1]
    assert "merged #7" in page and "no sync PR" in page and "swept" in page
    assert 'data-repo="alpha"' in page and 'data-repo="beta"' in page, "a ledger's grant and a board's"
    assert ("Its running settings are on" in page) is (not cut_over)


def test_the_omit_leaves_out_what_no_card_draws(tmp_path):
    from shiftlead.ui import app as ui

    got = _served(_readings("/r/alpha", "/r/beta"), ui.REPOS_OMIT_SETTINGS)["/r/alpha"]
    assert not {"completed", "synopses", "pr_orders", "work_orders", "seams"} & set(got)
    assert not {"entries", "needs", "recent"} & set(got["ledger"]) and "recent" not in got["prs"]
    assert not {"items", "carried"} & set(got["boards"]["boards"][0])
    assert got["prs"]["open"] and got["boards"]["boards"][0]["swept"] and got["ledger"]["delegates"]


@pytest.mark.parametrize(
    ("kept", "cut_over", "lists"),
    [("fleet", True, 0), ([], True, 0), (None, True, 1), ("fleet", False, 1)],
    ids=["kept", "empty fleet", "none kept", "not cut over"],
)
def test_a_load_asks_each_read_once_and_list_only_where_it_must(tmp_path, monkeypatch, kept, cut_over, lists):
    from shiftlead.ui import app as ui

    alpha, beta = _world(tmp_path)
    fleet = _fleet(alpha)
    records = ui.mail_records(fleet) if kept == "fleet" else kept
    monkeypatch.setattr(ui.Readings, "kept_records", lambda self: records)
    log: list = []
    base = _fake(log, _readings(alpha, beta), _settings(cut_over), fleet)
    together: dict = {}

    class Fake(base):
        async def call(self, method, **kw):
            if method in READS:  # each waits for all seven to be out, so a read asked in turn never ends
                barrier = together.setdefault("barrier", asyncio.Barrier(len(READS)))
                got = await super().call(method, **kw)
                await asyncio.wait_for(barrier.wait(), 5)
                return got
            return await super().call(method, **kw)

    c = client(monkeypatch, tmp_path, Fake)
    for ttl in (None, -1):  # a first load, and one past the five seconds of the last
        if ttl is not None:
            monkeypatch.setattr(ui, "DEFS_TTL", ttl)
        log.clear()
        together.clear()  # each request has a loop of its own
        assert c.get("/settings").status_code == 200
        asked = [m for m, _ in log]
        assert {m: asked.count(m) for m in READS} == dict.fromkeys(READS, 1), asked
        assert asked.count("list") == lists, asked


def test_a_settings_read_that_fails_leaves_the_next_page_to_make_its_own(tmp_path, monkeypatch):
    from shiftlead.ui import uiconf

    alpha, beta = _world(tmp_path)
    log: list = []
    fails = {"on": True}
    person = {"open_in": {"label": "Zed", "url": "zed://{path}", "file": "zed://file{path}"}}
    base = _fake(log, _readings(alpha, beta), {**_settings(True), "person": person}, _fleet(alpha))

    class Fake(base):
        async def call(self, method, **kw):
            if method == "settings" and fails["on"]:
                log.append((method, kw))
                raise AgentError("no")
            return await super().call(method, **kw)

    def reads(path: str) -> int:
        log.clear()
        c.get(path)
        return [m for m, _ in log].count("settings")

    c = client(monkeypatch, tmp_path, Fake)
    try:
        assert reads("/settings") == 1
        assert reads("/nothing-here") == 1, "the failed read did not count"
        fails["on"] = False
        log.clear()
        page = c.get("/settings").text
        assert "in Zed" in page, "the editor button is drawn from the answer this request read"
        assert reads("/nothing-here") == 0, "and it counts for the five seconds after"
    finally:
        uiconf.set_read({})


def test_the_kept_records_draw_what_the_list_drew(tmp_path):
    from shiftlead.ui import app as ui
    from shiftlead.ui import settings_page as setmod

    alpha, beta = _world(tmp_path)
    full = [{**s, "tail": ["x" * 100], "progress": []} for s in _fleet(alpha)]
    kept = ui.mail_records(full)
    readings, switch = _readings(alpha, beta), _settings(True)["sweep"]
    profiles = {"p1": None}
    for checkouts in ([alpha, beta],):
        assert setmod.sweep_card(switch, checkouts, kept, readings, profiles) == setmod.sweep_card(
            switch, checkouts, full, readings, profiles
        )
    assert director_work.seat_name(kept) == director_work.seat_name(full) == "boss"
    assert setmod.director_grants(readings, director_work.seat_name(kept)) == setmod.director_grants(
        readings, director_work.seat_name(full)
    )
    usage = {p: {"tool": "claude", "account": p, "windows": []} for p in ("p1", "p2")}
    assert ui.usage_accounts(usage, kept) == ui.usage_accounts(usage, full)


async def test_a_record_s_state_moving_moves_no_revision_of_the_rows():
    from shiftlead.ui import app as ui

    fleet = [{"id": "s1", "name": "w", "state": "working"}]

    async def build():
        return {"board": ([], ""), "repos_n": {}, "records": ui.mail_records(fleet)}

    keeper = rows.RowsKeeper(build, client=lambda: None)
    assert await keeper.build_once()
    rev = keeper.rev
    fleet[0]["state"] = "idle"
    assert await keeper.build_once()
    assert keeper.rev == rev and keeper.records()[0]["state"] == "idle"
