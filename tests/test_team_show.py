"""`ao team show`'s read (design §4.9d *Controls and verbs*, TD-2060): the login rows from the host's reads, and the
reply the page draws from, for a team before the cut-over, on this host and on a node."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from types import SimpleNamespace

import yaml

from sessionorc import teamstore as ts
from sessionorc.agent_settings import SettingsMixin
from shiftlead import flow3, team_show

NOW = datetime(2026, 11, 23, 12, tzinfo=UTC)
_TWO_HOURS_AGO = "2026-11-23T10:00:00Z"
FLOW = {
    "format": 3,
    "name": "build",
    "stages": [
        {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "Check"},
        {"name": "Check", "does": "review", "model": "fable", "ship": "merge", "changes-wanted": "Build"},
    ],
    "audits": [{"name": "Docs", "model": "sonnet", "every": "6 hours", "brief": "docs"}],
}
HEAD = {"word": "running", "sessions": 2, "by": None}


NOT_CHECKED = "not checked: node1 has not reported its logins"


def _doc(**team):
    entry = {"repo": "shiftlead", "host": "home", "flow": "build", "logins": ["claude:a", "claude:b"], **team}
    return {"cut_over": "2026-12-01", "teams": {"t": entry}}


def _row(models, state="signed_in", account="acct", **more):
    return {"state": state, "account": account, "models": list(models), **more}


def _read(state="signed_in"):
    account = {"key": "acct", "models": {"families": ["opus", "fable"]}}
    login = {"name": "a", "label": "Mine", "account": "acct", "state": state, "pin": None}
    return {"tools": [{"adapter": "claude", "accounts": [account], "logins": [login]}]}


def test_login_rows_carry_the_accounts_models_and_state():
    got = ts.login_rows(_read(), {}, now=NOW)
    assert got == {
        "claude:a": {
            "label": "Mine",
            "state": "signed_in",
            "account": "acct",
            "pin": None,
            "version": None,
            "host": None,
            "needs_ok": [],
            "asks": False,
            "mismatch": False,
            "models": ["opus", "fable"],
            "models_unread": False,
            "at_reserve": False,
        }
    }


def test_a_login_whose_accounts_model_table_was_not_read_is_marked_unread():
    """TD-2582: an account whose `models` reading failed (no families, unconfirmed) is told apart from one that offers
    none, so a node's pick waits on it rather than refusing *no login offers*."""
    read = _read()
    read["tools"][0]["accounts"][0]["models"] = {"families": [], "default": None, "unconfirmed": True}
    assert ts.login_rows(read, {}, now=NOW)["claude:a"]["models_unread"] is True
    rows = ts.login_rows(read, {}, now=NOW)
    assert ts.models_unread(["claude:a"], rows) == ["claude:a"]
    assert ts.models_unread(["claude:a"], {"claude:a": {**rows["claude:a"], "state": "limited"}}) == []


def test_the_teams_reserve_is_added_to_the_line():
    window = {"label": "week", "pct": 75, "reserve": 20, "resets": "2026-11-27T00:00:00Z"}
    gate = {"acct": {"windows": [window]}}
    assert ts.login_rows(_read(), gate, 0, NOW)["claude:a"]["at_reserve"] is False
    assert ts.login_rows(_read(), gate, 10, NOW)["claude:a"]["at_reserve"] is True


def test_a_window_the_gate_has_no_number_for_is_not_at_the_reserve():
    window = {"label": "week", "pct": 99, "reserve": 20, "resets": "2026-11-20T00:00:00Z"}
    assert ts.login_rows(_read(), {"acct": {"windows": [window]}}, 0, NOW)["claude:a"]["at_reserve"] is False


def test_a_metered_account_is_at_its_reserve_once_its_amount_is_spent():
    row = {"label": "month", "reserve": 50, "metered": True, "pct": 100, "resets": "2026-12-01T00:00:00Z"}
    assert ts.login_rows(_read(), {"acct": {"windows": [row]}}, 0, NOW)["claude:a"]["at_reserve"] is True


def test_a_teams_reserve_lowers_a_metered_line_and_a_past_reset_is_no_number():
    row = {"label": "month", "reserve": 50, "metered": True, "pct": 95, "resets": "2026-12-01T00:00:00Z"}
    assert ts.login_rows(_read(), {"acct": {"windows": [row]}}, 0, NOW)["claude:a"]["at_reserve"] is False
    assert ts.login_rows(_read(), {"acct": {"windows": [row]}}, 10, NOW)["claude:a"]["at_reserve"] is True
    ended = {**row, "pct": 100, "resets": "2026-11-20T00:00:00Z"}
    assert ts.login_rows(_read(), {"acct": {"windows": [ended]}}, 0, NOW)["claude:a"]["at_reserve"] is False


def test_a_mixed_account_is_read_by_the_rows_of_the_logins_billing():
    spent = {"label": "month", "reserve": 50, "metered": True, "pct": 100, "resets": "2026-12-01T00:00:00Z"}
    gate = {"acct": {"billing": "mixed", "windows": [spent]}}
    assert ts.login_rows(_read(), gate, 0, NOW)["claude:a"]["at_reserve"] is False
    read = _read()
    read["tools"][0]["logins"][0]["settings"] = {"billing": "metered"}
    assert ts.login_rows(read, gate, 0, NOW)["claude:a"]["at_reserve"] is True


def _projected(row_windows, reading_windows, billing="subscription"):
    host = SimpleNamespace(_usage={}, _usage_acct={"acct": {"windows": reading_windows, "fetched": _TWO_HOURS_AGO}})
    accounts = {"acct": {"billing": billing, "profiles": ["a"], "windows": row_windows}}
    return SettingsMixin._projected(host, accounts, {}, NOW)["acct"]["windows"]


def test_a_stale_metered_reading_does_not_age_out_of_its_spent_amount():
    spent = {"label": "month", "reserve": 50, "metered": True, "pct": 100, "resets": "2026-12-01T00:00:00Z"}
    rows = _projected([spent], [{"label": "month", "pct": 100, "resets": "2026-12-01T00:00:00Z"}], "metered")
    assert rows == [spent]
    gate = {"acct": {"billing": "metered", "windows": rows}}
    assert ts.login_rows(_read(), gate, 0, NOW)["claude:a"]["at_reserve"] is True


def test_a_subscription_window_lays_nothing_on_a_metered_row_of_the_same_label():
    spent = {"label": "month", "reserve": 50, "metered": True, "pct": 100, "resets": "2026-12-01T00:00:00Z"}
    plan = {"label": "month", "reserve": 10, "pct": 20, "resets": "2026-12-01T00:00:00Z"}
    reading = [{"label": "month", "pct": 20, "resets": "2026-12-01T00:00:00Z"}]
    metered, subscription = _projected([spent, plan], reading, "mixed")
    assert metered == spent
    assert subscription["unknown"] == "rate"


def test_a_broken_copy_of_the_flow_costs_the_flow_and_never_the_read(tmp_path, monkeypatch):
    class Store:
        def __init__(self, root):
            pass

        def flow(self, team):
            return "a: ["

        def entries(self):
            return {}

        def reading(self):
            return contextlib.nullcontext()

    (tmp_path / "shiftlead").mkdir()
    monkeypatch.setattr(team_show, "StageStore", Store)
    monkeypatch.setattr(team_show.flow_save, "listing", lambda roots: {"flows": []})
    got = team_show.call(team="t", doc=_doc(), rows={}, head=HEAD, here="home", roots=[tmp_path / "shiftlead"])
    assert "could not be read" in got["unread"] and got["flow"]["read"] is False and got["cannot_run"] is None


def test_stages_that_are_not_a_list_read_as_none():
    got = team_show.view("t", _doc(), {}, HEAD, "home", {"stages": 5, "audits": 5}, ())
    assert got["flow"]["stages"] == [] and got["audits"] == []


def test_a_team_not_switched_says_after_the_switch_over():
    got = team_show.view("t", {"teams": {"t": {"until": "2026-12-01"}}}, {}, HEAD, "home", None, ())
    assert not got["switched"] and got["note"] == ts.BEFORE and got["flow"] is None and got["logins"] == []
    assert got["settings"] == {"until": "2026-12-01"} and got["head"]["sessions"] == 2


def test_the_show_names_each_stages_login_number_and_entries():
    rows = {"claude:a": _row(["opus"], state="limited"), "claude:b": _row(["opus", "fable", "sonnet"], account="b")}
    records = [
        {"id": "TD-2", "team": "t", "flow": "build", "stage": "check", "holder": None, "waits": "person"},
        {"id": "TD-1", "team": "t", "flow": "build", "stage": "build", "holder": "x"},
        {"id": "TD-3", "team": "t", "flow": "build", "stage": "build", "closed_at": "2026-11-01T00:00:00Z"},
        {"id": "TD-4", "team": "other", "flow": "other", "stage": "build"},
    ]
    doc = _doc(at_once={"build": 2, "gone": 1}, most=4, label="Grind")
    got = team_show.view("t", doc, rows, HEAD, "home", FLOW, records)
    build, check = got["flow"]["stages"]
    assert build["now"]["login"] == "claude:b" and build["at_once"] == 2
    assert [e["id"] for e in build["entries"]] == ["TD-1"]
    assert check["entries"][0]["waits"] == "person"
    assert got["flow"]["no_such_stage"] == {"gone": 1}
    assert got["audits"][0]["now"]["login"] == "claude:b"
    assert got["head"]["most"] == 4 and got["label"] == "Grind" and got["builtins"] == "default"
    assert [lg["why"] for lg in got["logins"]] == ["limited", None] and got["cannot_run"] is None


def test_two_teams_of_one_repo_on_one_flow_each_list_only_their_own_entries():
    entry = {"repo": "shiftlead", "host": "home", "flow": "build", "logins": ["claude:a"]}
    doc = {"cut_over": "2026-12-01", "teams": {"t": dict(entry), "u": dict(entry)}}
    records = [
        {"id": "TD-1", "team": "t", "flow": "build", "stage": "build"},
        {"id": "TD-2", "team": "u", "flow": "build", "stage": "build"},
    ]
    for team, tid in (("t", "TD-1"), ("u", "TD-2")):
        build = team_show.view(team, doc, {}, HEAD, "home", FLOW, records)["flow"]["stages"][0]
        assert [e["id"] for e in build["entries"]] == [tid]


def test_a_model_no_login_offers_is_cannot_run_and_a_login_off_the_flow_says_so():
    rows = {"claude:a": _row(["opus"]), "claude:b": _row(["haiku"], account="b")}
    got = team_show.view("t", _doc(), rows, HEAD, "home", FLOW, ())
    assert got["cannot_run"] == "t cannot run build: no login in its list offers fable"
    assert [lg["runs_nothing"] for lg in got["logins"]] == [False, True]


def test_a_model_offered_only_by_unusable_logins_waits():
    rows = {"claude:a": _row(["opus", "fable", "sonnet"], state="limited"), "claude:b": _row([], account="b")}
    got = team_show.view("t", _doc(), rows, HEAD, "home", FLOW, ())
    assert got["cannot_run"] is None and got["flow"]["stages"][0]["now"]["state"] == "waits"


def test_a_team_on_a_node_with_no_report_held_makes_no_check_of_its_logins():
    got = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", FLOW, ())
    assert got["cannot_run"] is None and got["note"] == NOT_CHECKED
    assert got["logins"][0] == {"login": "claude:a", "tool": None, "name": "a", "state": "not_read"}
    assert got["flow"]["stages"][0]["now"]["state"] == "not_read"


def test_a_login_on_the_account_of_an_unusable_login_above_it_is_passed_over():
    rows = {
        "claude:a": {"state": "signed_in", "account": "acct", "models": ["opus"], "at_reserve": True},
        "claude:b": {"state": "signed_in", "account": "acct", "models": ["opus"]},
        "claude:c": {"state": "signed_in", "account": "other", "models": ["opus"]},
    }
    order = list(rows)
    assert ts.reasons(order, rows) == {
        "claude:a": "at its reserve",
        "claude:b": "shares an account with an unusable login above it",
        "claude:c": None,
    }
    assert ts.pick(order, "opus", rows)["login"] == "claude:c"
    shown = team_show.view("t", _doc(logins=order), rows, HEAD, "home", FLOW, ())["logins"]
    assert [x["why"] for x in shown][1] == "shares an account with an unusable login above it"


def _keys(lines):
    return [(x["head"], x["stops"], x["end"]) for x in lines]


def test_the_route_map_draws_each_built_in_flow_by_the_rule():
    read = {n: yaml.safe_load((flow3.PACKAGE_DIR / n / "flow.yml").read_text())["stages"] for n in flow3.BUILTIN}
    assert _keys(flow3.route_lines(read["build"])) == [("Every entry", ["build"], "merged")]
    assert _keys(flow3.route_lines(read["build-review"])) == [("Every entry", ["build", "review"], "merged")]
    assert _keys(flow3.route_lines(read["design-wise"])) == [
        ("Entries that need a design first", ["design", "first-read", "second-read", "fact-check"], "merged"),
        ("Entries ready to build", ["build", "review", "protected-read"], "merged"),
    ]


def test_a_stage_on_no_line_a_loop_and_the_person_end_a_line_as_the_rule_says():
    stages = [
        {"name": "Build", "does": "build", "takes": "any", "work-pushed": "Check"},
        {"name": "Check", "does": "review", "ship": {"to": "person"}},
        {"name": "Spare", "does": "build", "work-pushed": "merge"},
        {"name": "Loop", "does": "build", "takes": "other", "work-pushed": "Back"},
        {"name": "Back", "does": "review", "ship": "Loop"},
    ]
    got = flow3.route_lines(stages)
    assert _keys(got) == [
        ("Every entry", ["build", "check"], "you"),
        ("Entries ready to build", ["loop", "back"], "back"),
        (flow3.ROUTE_OTHER, ["spare"], None),
    ]
    assert got[1]["back_to"] == "loop" and got[2]["other"] is True


def test_a_record_the_flow_cannot_place_is_drawn_as_such():
    records = [
        {"id": "TD-1", "team": "t", "stage": "build", "asked": {"at": _TWO_HOURS_AGO}, "waits": "person"},
        {"id": "TD-2", "team": "t", "stage": "gone", "waits": "person", "asked": {"at": _TWO_HOURS_AGO}},
        {"id": "TD-3", "team": "t", "stage": "gone", "holder": "x"},
        {"id": "TD-4", "team": "t", "stage": "gone", "closed_at": _TWO_HOURS_AGO},
    ]
    flow = team_show.view("t", _doc(), {}, HEAD, "home", FLOW, records)["flow"]
    assert flow["stages"][0]["entries"][0]["asked_at"] == _TWO_HOURS_AGO
    assert [e["id"] for e in flow["gone"]] == ["TD-2"] and [e["id"] for e in flow["unplaced"]] == ["TD-3"]
    unread = team_show.view("t", _doc(), {}, HEAD, "home", None, records)["flow"]
    assert unread["gone"] == [] and [e["id"] for e in unread["unplaced"]] == ["TD-1", "TD-2", "TD-3"]


def test_open_records_are_named_for_delete_and_another_teams_are_not(tmp_path, monkeypatch):
    root = tmp_path / "shiftlead"
    root.mkdir()
    rows = {
        "TD-2": {"id": "TD-2", "team": "t", "stage": "build", "waits": "person"},
        "TD-1": {"id": "TD-1", "team": "t", "stage": "check", "waits": None},
        "TD-3": {"id": "TD-3", "team": "other", "stage": "build", "waits": None},
        "TD-4": {"id": "TD-4", "team": "t", "stage": "build", "closed_at": "2026-11-20"},
    }
    monkeypatch.setattr(team_show, "StageStore", lambda r: SimpleNamespace(entries=lambda: rows))
    assert team_show.open_records("t", "shiftlead", [root]) == ["TD-1 is in check", "TD-2 waits on you"]


# -- an audit's next clock (TD-2053) ---------------------------------------------------------------------------------


def test_each_audit_is_drawn_with_when_it_next_comes_round(tmp_path, monkeypatch):
    code = {"name": "Code", "model": "sonnet", "every": "3 merged-pull-requests", "touching": ["src/**"]}
    flow = {**FLOW, "audits": [*FLOW["audits"], code]}
    runs = {"docs": {"started_at": _TWO_HOURS_AGO, "holder": None, "base": "b0"}, "code": {"base": "b1"}}
    seen: list[tuple] = []
    store = SimpleNamespace(audit=lambda team, key: runs.get(key))

    def merged(root, ref):
        seen.append(("count", ref))

        def count(base, touching=None):
            seen.append(("touching", touching))  # the Team page's *n to go* reads the run's own count (TD-3037)
            return {"b1": 1}.get(base)

        return count

    monkeypatch.setattr(team_show.stage_audit_pass, "merged_since", merged)
    monkeypatch.setattr(team_show.gitinfo, "default_branch", lambda root: "main")
    got = team_show.audit_rounds("t", flow, store, tmp_path, NOW)
    assert got == {"docs": "in 4h", "code": "2 to go"} and seen == [("count", "origin/main"), ("touching", ["src/**"])]
    view = team_show.view("t", _doc(), {}, HEAD, "home", flow, (), rounds=got)
    assert [(a["name"], a["next"]) for a in view["audits"]] == [("Docs", "in 4h"), ("Code", "2 to go")]
    assert team_show.view("t", _doc(), {}, HEAD, "home", flow, ())["audits"][0]["next"] is None


def test_an_audit_whose_record_cannot_be_read_has_no_next_clock(tmp_path):
    def boom(team, key):
        raise ValueError("bad json")

    assert team_show.audit_rounds("t", FLOW, SimpleNamespace(audit=boom), tmp_path, NOW) == {}
    assert team_show.audit_rounds("t", FLOW, None, tmp_path, NOW) == {}
    assert team_show.audit_rounds("t", FLOW, SimpleNamespace(audit=lambda team, key: [1]), tmp_path, NOW) == {}
    assert team_show.audit_rounds("t", None, SimpleNamespace(audit=boom), tmp_path, NOW) == {}


class _AuditStore:
    """A state branch holding the team's copy of `FLOW`, its entries read or broken (TD-2190)."""

    def __init__(self, root, broken=False):
        self.root, self.broken = root, broken

    def flow(self, team):
        return yaml.safe_dump(FLOW)

    def entries(self):
        if self.broken:
            raise ValueError("bad json")
        return {}

    def reading(self):
        return contextlib.nullcontext()


def test_the_call_hands_the_page_each_audits_next_clock(tmp_path, monkeypatch):
    root = tmp_path / "shiftlead"
    root.mkdir()
    seen: list[tuple] = []

    def rounds(team, flow_doc, store, at, **held):
        seen.append((team, flow_doc["name"], at))
        return {"docs": "in 4h"}

    monkeypatch.setattr(team_show, "StageStore", _AuditStore)
    monkeypatch.setattr(team_show, "audit_rounds", rounds)
    got = team_show.call(team="t", doc=_doc(), rows={}, head=HEAD, here="home", roots=[root])
    assert got["unread"] is None and seen == [("t", "build", root)]
    assert [(a["name"], a["next"]) for a in got["audits"]] == [("Docs", "in 4h")]


def test_the_call_reads_the_copy_and_the_records_over_one_tip_though_a_push_lands_between(tmp_path, monkeypatch):
    """§4.9c *The records are read once* (TD-2586): the page's reads are one reading from the store, so the home's own
    push landing after the flow copy is read and before the records are is not half seen."""
    import subprocess
    import threading

    from shiftlead.stagerecord import StageStore, new_record

    origin, root = tmp_path / "o.git", tmp_path / "shiftlead"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    for args in (
        ("config", "user.email", "t@example.com"),
        ("config", "user.name", "t"),
        ("remote", "add", "origin", str(origin)),
        ("commit", "-q", "--allow-empty", "-m", "init"),
        ("push", "-q", "origin", "main"),
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    home = StageStore(root)
    home.ensure_branch()
    home.put_flow("t", yaml.safe_dump(FLOW))
    home.put_entry(new_record("TD-1", "build", "Build", team="t"), "entered")

    class Racing(StageStore):
        def flow(self, team):
            got = super().flow(team)
            push = threading.Thread(  # another thread of the home writes, as an act or `ao stage end` would
                target=lambda: StageStore(root).put_entry(new_record("TD-2", "build", "Build", team="t"), "entered")
            )
            push.start()
            push.join(timeout=60)
            return got

    monkeypatch.setattr(team_show, "StageStore", Racing)
    monkeypatch.setattr(team_show.flow_save, "listing", lambda roots: {"flows": []})
    got = team_show.call(team="t", doc=_doc(), rows={}, head=HEAD, here="home", roots=[root])
    assert got["unread"] is None and "TD-1" in str(got) and "TD-2" not in str(got)
    assert set(StageStore(root).entries()) == {"TD-1", "TD-2"}, "the push landed, after the page's one reading"


def test_a_state_branch_that_cannot_be_read_draws_no_next_clock(tmp_path, monkeypatch):
    root = tmp_path / "shiftlead"
    root.mkdir()
    monkeypatch.setattr(team_show, "StageStore", lambda r: _AuditStore(r, broken=True))
    monkeypatch.setattr(team_show, "audit_rounds", lambda *a, **k: {"docs": "in 4h"})
    got = team_show.call(team="t", doc=_doc(), rows={}, head=HEAD, here="home", roots=[root])
    assert "could not be read" in got["unread"]
    assert [(a["name"], a["next"]) for a in got["audits"]] == [("Docs", None)]


def test_the_call_hands_the_homes_node_mark_to_the_reading(tmp_path, monkeypatch):
    """TD-2277: `call` is the one road by which the host record's mark reaches `team_show`, so a node team's standing
    mark makes the reading say it cannot run (§4.9d *A team on a node*)."""
    root = tmp_path / "shiftlead"
    root.mkdir()
    monkeypatch.setattr(team_show, "StageStore", _AuditStore)
    monkeypatch.setattr(team_show, "audit_rounds", lambda *a, **k: {})
    mark = {"model": "opus", "logins": ["claude:a", "claude:b"], "flow": "build", "at": _TWO_HOURS_AGO}
    got = team_show.call(
        team="t", doc=_doc(host="node1"), rows={}, head=HEAD, here="home", roots=[root], node_mark=mark
    )
    assert got["cannot_run"] == "t cannot run build: no login in its list offers opus on node1"


def test_a_team_on_a_node_cannot_run_while_the_homes_mark_names_its_list_and_flow():
    """§4.9d *A team on a node*, TD-2068: the mark holds until the team's list or its flow changes."""
    mark = {"model": "opus", "logins": ["claude:a", "claude:b"], "flow": "build", "at": _TWO_HOURS_AGO}
    got = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", FLOW, (), node_mark=mark)
    assert got["cannot_run"] == "t cannot run build: no login in its list offers opus on node1"
    assert got["note"] == NOT_CHECKED
    for changed in ({"logins": ["claude:b"]}, {"flow": "other"}, {"model": ""}):
        again = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", FLOW, (), node_mark={**mark, **changed})
        assert again["cannot_run"] is None, changed
    here = team_show.view(
        "t", _doc(), {"claude:a": _row(["opus", "fable", "sonnet"])}, HEAD, "home", FLOW, (), node_mark=mark
    )
    assert here["cannot_run"] is None, "a team on the home's own host is read from its logins"


def test_a_node_teams_mark_goes_once_its_flow_asks_no_stage_or_audit_for_the_model():
    """§4.9d *A team on a node*, TD-2269: an edited flow, under its name, that asks no longer for the marked model
    reads no mark; one whose audit still asks for it keeps it, and a flow not read leaves it standing."""
    mark = {"model": "opus", "logins": ["claude:a", "claude:b"], "flow": "build", "at": _TWO_HOURS_AGO}
    stages = [{**FLOW["stages"][0], "model": "sonnet"}, FLOW["stages"][1]]
    edited = {**FLOW, "stages": stages}
    got = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", edited, (), node_mark=mark)
    assert got["cannot_run"] is None
    on_audit = {**edited, "audits": [{**FLOW["audits"][0], "model": "opus"}]}
    kept = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", on_audit, (), node_mark=mark)
    assert kept["cannot_run"] == "t cannot run build: no login in its list offers opus on node1"
    unread = team_show.view("t", _doc(host="node1"), {}, HEAD, "home", None, (), node_mark=mark)
    assert unread["cannot_run"] == "t cannot run build: no login in its list offers opus on node1"


def test_a_down_nodes_report_whose_time_cannot_be_read_is_said_as_last_reported():
    """TD-3228 (§4.9d *A team on a node*): a held report, its link down, with no time that parses says no age."""
    for passed in (None, "", "yesterday"):
        node = ts.HostLogins("laptop", {}, {"tools": []}, passed_at=passed, up=False)
        assert team_show.node_note(node) == "as laptop last reported"
    assert team_show.node_note(ts.HostLogins("laptop", {}, {"tools": []}, passed_at="yesterday")) is None, "link up"


def test_an_audit_turned_off_needs_no_model_and_no_login():
    """TD-3644 (§4.9c *`every: never` turns an audit off*): its model, which no login offers, keeps no team from
    running."""
    rows = {"claude:a": _row(["opus", "fable"])}
    audit = {**FLOW["audits"][0], "every": "never"}
    got = team_show.view("t", _doc(), rows, HEAD, "home", {**FLOW, "audits": [audit]}, ())
    assert got["cannot_run"] is None
    assert got["audits"][0]["every"] == "never" and got["audits"][0]["cure"] is None
    on = team_show.view("t", _doc(), rows, HEAD, "home", FLOW, ())
    assert on["cannot_run"] == "t cannot run build: no login in its list offers sonnet"


# -- a `list:` audit's next clock is the repo's, and says what holds it (TD-4101) -----------------------------------

_LISTED = {"name": "Waste", "model": "opus", "every": "6 hours", "list": 5, "brief": "waste"}
_OLD = "2026-11-01T00:00:00Z"
_END = {"outcome": "findings-filed", "entry": "TD-9", "pr": 7}


def _ran(**more):
    return {"started_at": _OLD, "holder": None, "base": "b0", **more}


def _listed_next(
    monkeypatch, tmp_path, records, *, born=None, open_entry=True, pr="MERGED", started=(), live=(), audit=_LISTED
):
    """What the page draws beside the `list:` audit for team `t`, the repo's run records given by team."""
    store = SimpleNamespace(
        audit=lambda team, key: records.get(team), audits=lambda: {(t, "waste"): r for t, r in records.items()}
    )
    monkeypatch.setattr(team_show.gitinfo, "default_branch", lambda root: "main")
    monkeypatch.setattr(team_show.stage_audit_pass, "born", lambda root, ref: lambda: born)
    monkeypatch.setattr(team_show.stage_audit_pass, "pr_state", lambda root: lambda n: pr)
    monkeypatch.setattr(team_show.stage_audit_pass, "entry_open", lambda root, ref, path: lambda tid: open_entry)
    monkeypatch.setattr(team_show.ledger, "ledger_path", lambda root: "docs/ledger")
    sessions = team_show.SessionsRead({a: SimpleNamespace(state="working") for a in live}, frozenset(), frozenset())
    got = team_show.audit_rounds(
        "t", {**FLOW, "audits": [audit]}, store, tmp_path, NOW, sessions=sessions, started=started
    )
    return got.get("waste")


def test_a_list_audit_held_by_another_teams_run_is_not_due(tmp_path, monkeypatch):
    theirs = _ran(started_at=_TWO_HOURS_AGO, holder="ao-x")
    records = {"t": _ran(), "other": theirs}
    for held_by in ({"started": ("other",)}, {"live": ("ao-x",)}):
        assert _listed_next(monkeypatch, tmp_path, records, **held_by) == "waits for other's run"
    # a stopped team's holder whose session is gone holds nothing: the clock is that run's start
    assert _listed_next(monkeypatch, tmp_path, records) == "in 4h"
    # the team's own run reads as any audit's does
    assert _listed_next(monkeypatch, tmp_path, {"t": _ran(holder="ao-me")}) == "running now"


def test_a_list_audits_clock_is_the_repos_newest_start(tmp_path, monkeypatch):
    records = {"t": _ran(), "other": _ran(started_at=_TWO_HOURS_AGO)}
    assert _listed_next(monkeypatch, tmp_path, records) == "in 4h"


def test_a_list_audit_in_a_young_repo_is_not_due(tmp_path, monkeypatch):
    born = datetime(2026, 11, 23, 10, tzinfo=UTC)
    assert _listed_next(monkeypatch, tmp_path, {}, born=born) == "in 4h"
    assert _listed_next(monkeypatch, tmp_path, {}, born=datetime(2026, 11, 1, tzinfo=UTC)) == "due now"
    assert _listed_next(monkeypatch, tmp_path, {}, born=None) == ""  # not read: never a guess of due


def test_a_list_audit_waits_for_its_last_list(tmp_path, monkeypatch):
    records = {"t": _ran(ends=[_END])}
    waits = "waits for the last list"
    assert _listed_next(monkeypatch, tmp_path, records) == waits  # the entry is open
    assert _listed_next(monkeypatch, tmp_path, records, pr="OPEN", open_entry=False) == waits
    assert _listed_next(monkeypatch, tmp_path, records, pr=None) == waits  # unread counts as open
    assert _listed_next(monkeypatch, tmp_path, records, open_entry=None) == waits
    assert _listed_next(monkeypatch, tmp_path, {"t": _ran(ends=["junk"])}) == waits  # hand-edited
    assert _listed_next(monkeypatch, tmp_path, records, open_entry=False) == "due now"  # answered
    assert _listed_next(monkeypatch, tmp_path, records, pr="CLOSED") == "due now"  # closed unmerged: reached nobody
    # another team's list holds this team's too
    newer = _ran(started_at="2026-11-02T00:00:00Z", ends=[_END])
    assert _listed_next(monkeypatch, tmp_path, {"t": _ran(), "other": newer}) == waits
    # while the clock runs, the time left is what is said
    assert _listed_next(monkeypatch, tmp_path, {"t": _ran(started_at=_TWO_HOURS_AGO, ends=[_END])}) == "in 4h"


def test_a_list_audit_turned_off_reads_off(tmp_path, monkeypatch):
    assert _listed_next(monkeypatch, tmp_path, {}, audit={**_LISTED, "every": "never"}) == "off"


def test_the_page_read_is_given_the_homes_started_teams_and_sessions(tmp_path, monkeypatch):
    """`call` hands `audit_rounds` what says whether another team's `list:` run still holds."""
    root = tmp_path / "shiftlead"
    root.mkdir()
    seen: dict = {}

    def rounds(*a, **k):
        seen.update(k)
        return {}

    monkeypatch.setattr(team_show, "audit_rounds", rounds)
    monkeypatch.setattr(team_show, "StageStore", _AuditStore)
    monkeypatch.setattr(team_show.cadence, "sets_no_precheck", lambda r: False)
    doc = _doc()
    doc["teams"]["other"] = {**doc["teams"]["t"]}
    team_show.call(
        team="t",
        doc=doc,
        rows={},
        head=HEAD,
        here="home",
        roots=[root],
        marks={"other": {"started": {"since": _TWO_HOURS_AGO}}},
        graph={"ao-x": SimpleNamespace(state="working", outbox=[])},
    )
    assert seen["started"] == ("other",)
    assert {"ao-x", "ao-x@home"} <= set(seen["sessions"].sessions) and "home" in seen["sessions"].read_nodes
