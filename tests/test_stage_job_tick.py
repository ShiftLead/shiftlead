"""The two built-in seats' passes as the tick takes them (design §4.9d *How each one runs*, TD-2053)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from shiftlead import stage_fetch, stage_job, stage_job_make, stage_job_tick
from shiftlead.stage_fetch import SessionsRead
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
FLOW = {"stages": [{"name": "build", "takes": "other"}, {"name": "review", "takes": "none"}]}


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def store(tmp_path: Path) -> StageStore:
    origin, root = tmp_path / "o.git", tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    git(root, "push", "-q", "origin", "main")
    s = StageStore(root)
    s.ensure_branch()
    return s


def reach(started: list[str]) -> stage_job_make.JobReach:
    def start(record, _came, freed=False):
        started.append(record["id"])
        return f"s-{len(started)}"

    return stage_job_make.JobReach(start, lambda h, r: None, lambda r, why: "aaaa0001", lambda i: None, lambda h: None)


def a_run(store: StageStore, made: list[str], **over: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "now": NOW,
        "orders": [{"id": "board:1a2b3c4d", "decided": {"date": "2026-11-24"}}],
        "pr_orders": [{"id": "pr:4", "pr": 4, "pr_order": True, "red_since": "2026-11-20"}],
        "boards": {"boards": []},
        "rows": [{"number": 4, "state": "open"}],
        "entries": [],
        "sessions": SessionsRead({}, frozenset(), frozenset()),
        "checkouts": {},
        "local": "h",
        "started": ["t"],
        "docs": {"t": FLOW},
        "may_start": True,
    }
    return stage_job_tick.run(store, reach(made), **{**args, **over})


def test_each_seat_offers_its_oldest_object(store):
    started: list[str] = []
    got = a_run(store, started)
    assert started == ["board-1a2b3c4d", "pr-4"]
    assert store.job("pr-4")["holder"] == "s-2" and store.job("board-1a2b3c4d")["team"] == "t"
    assert set(got) == set(stage_job.SEATS)


def test_no_started_team_offers_nothing(store):
    started: list[str] = []
    a_run(store, started, started=[], may_start=False)
    assert started == [] and store.jobs() == {}


def test_a_node_not_read_with_a_checkout_offers_no_pull_request(store):
    started: list[str] = []
    a_run(store, started, checkouts={"node2": ["/r"]})
    assert started == ["board-1a2b3c4d"]


def test_a_pickable_entrys_pull_request_is_the_entrys(store, monkeypatch):
    monkeypatch.setattr(stage_job_tick, "pickable_on", lambda e, team: True)
    seen: list[Any] = []

    def work(pickable, records, rows, *, held, repo):
        seen.append(list(pickable))
        return frozenset({4})

    monkeypatch.setattr(stage_job, "entries_work", work)
    started: list[str] = []
    a_run(store, started, entries=[{"id": "TD-7"}])
    assert seen == [["TD-7"]] and started == ["board-1a2b3c4d"]


def test_unread_records_run_neither_seat(store, monkeypatch):
    def boom():
        raise ValueError("bad")

    monkeypatch.setattr(store, "seen", boom)
    assert a_run(store, []) == dict.fromkeys(stage_job.SEATS)


def test_the_reach_starts_nothing_with_no_org_read(tmp_path):
    r = stage_job_tick.reach_for(lambda *a, **k: None, lambda: None, tmp_path, "r", local="h", hosts={}, docs={})
    assert r.start(stage_job.new_job("board-answers", "1a2b3c4d", "t", "x"), None) is None


def test_the_reach_starts_a_review_stages_session_where_the_record_stands_at_one(monkeypatch, tmp_path):
    org = type("Org", (), {"teams": {"t": object()}})()
    seen: list[tuple] = []

    def review(read, team, doc, record, **kw):
        seen.append(("review", record["stage"], kw["came"], kw["place"], kw["flow_dir"]))
        return "review-launch"

    def job(read, team, doc, record, model, **kw):
        seen.append(("job", record["stage"], model, kw["on_set"]))
        return "job-launch"

    monkeypatch.setattr(stage_job_tick.stage_job_start, "review_launch", review)
    monkeypatch.setattr(stage_job_tick.stage_job_start, "launch", job)
    monkeypatch.setattr(stage_job_tick.stage_start, "start", lambda call, read, team, got, **_k: {"id": got})
    monkeypatch.setattr(stage_job_tick.stage_start, "holder_of", lambda got, made: made["id"])
    monkeypatch.setattr(stage_job_tick.builtinstore, "sets", lambda sdoc: {"s": {}})
    monkeypatch.setattr(stage_job_tick.builtinstore, "repo_set", lambda sdoc, repo: "s")
    monkeypatch.setattr(stage_job_tick.builtinstore, "model", lambda entry, seat: "haiku")
    r = stage_job_tick.reach_for(
        lambda *a, **k: None,
        lambda: org,
        tmp_path,
        "r",
        local="h",
        hosts={},
        docs={"t": FLOW},
        flows_at={"t": ("repo", tmp_path / "f")},
        settings=dict,
    )
    record = stage_job.new_job("unheld-pull-requests", 4, "t", "x")
    assert r.start({**record, "stage": "review"}, "pushed") == "review-launch"
    assert r.start({**record, "stage": "build"}, None) == "job-launch"
    assert r.start(record, None) == "job-launch"
    assert seen == [
        ("review", "review", "pushed", "repo", tmp_path / "f"),
        ("job", "build", "haiku", "s"),
        ("job", None, "haiku", "s"),
    ]


def test_a_job_starts_on_the_set_its_repo_picked(monkeypatch, tmp_path):
    """TD-2258, design §4.9d *A repo uses one set*: with the real `builtinstore`, a job of repo `r`, which names the
    set `night`, launches on that set's model with `on_set` naming it, and one of a repo naming none on `default`'s."""
    org = type("Org", (), {"teams": {"t": object()}})()
    seen: list[tuple] = []

    def job(read, team, doc, record, model, **kw):
        seen.append((model, kw["on_set"]))
        return "job-launch"

    monkeypatch.setattr(stage_job_tick.stage_job_start, "launch", job)
    monkeypatch.setattr(stage_job_tick.stage_start, "start", lambda call, read, team, got, **_k: {"id": got})
    monkeypatch.setattr(stage_job_tick.stage_start, "holder_of", lambda got, made: made["id"])
    sdoc = {
        "builtins": {
            "default": {"models": {"unheld-pull-requests": "opus"}, "logins": []},
            "night": {"models": {"unheld-pull-requests": "haiku"}, "logins": []},
        },
        "repos": {"r": {"builtins": "night"}},
    }
    record = stage_job.new_job("unheld-pull-requests", 4, "t", "x")
    for repo in ("r", "q"):
        r = stage_job_tick.reach_for(
            lambda *a, **k: None,
            lambda: org,
            tmp_path,
            repo,
            local="h",
            hosts={},
            docs={"t": FLOW},
            settings=lambda: sdoc,
        )
        assert r.start(record, None) == "job-launch"
    assert seen == [("haiku", "night"), ("opus", "default")]


def test_a_job_waiting_merging_is_merged_after_the_seats_pass(store):
    record = {
        **stage_job.new_job("unheld-pull-requests", 4, "t", "2026-11-20T00:00:00Z"),
        "pr": 4,
        "stage": "build",
        "waits": "merging",
        "merging": {"head": "f" * 40, "stage": "build", "outcome": "work-pushed"},
    }
    store.put_job(record, "test: merging")
    landed: list[tuple[int, str]] = []
    gate_land = (lambda pr, head: {"verdict": "pass", "failed": []}, lambda pr, head: landed.append((pr, head)))
    made: list[str] = []
    rows = [{"number": 4, "state": "open", "head": "f" * 40}]
    got = a_run(store, made, rows=rows, gate_land=gate_land)
    assert landed == [(4, "f" * 40)] and "pr-4" not in made, "a job waiting on its merge is offered no session"
    assert got["unheld-pull-requests"][-1].act == stage_job_tick.MERGING
    assert a_run(store, [], rows=rows)["unheld-pull-requests"] is not None and len(landed) == 1, "no gate, no merge"


def a_merging_job(store: StageStore, team: str = "t") -> dict[str, Any]:
    record = {
        **stage_job.new_job("unheld-pull-requests", 4, team, "2026-11-20T00:00:00Z"),
        "pr": 4,
        "stage": "build",
        "waits": "merging",
        "merging": {"head": "f" * 40, "stage": "build", "outcome": "work-pushed"},
    }
    store.put_job(record, "test: merging")
    return record


def a_gate_land(gated: list[tuple[int, str]], landed: list[tuple[int, str]]) -> tuple[Any, Any]:
    def gate(pr: int, head: str) -> dict[str, Any]:
        gated.append((pr, head))
        return {"verdict": "pass", "failed": []}

    return gate, lambda pr, head: landed.append((pr, head))


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_job_whose_pull_request_is_no_longer_open_is_merged_by_nothing(store, state):
    a_merging_job(store)
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []
    rows = [{"number": 4, "state": state, "head": "f" * 40}]
    got = stage_job_tick.merges(store, rows, {"t": FLOW}, a_gate_land(gated, landed), reach([]))
    assert gated == [] and landed == [], f"a {state} pull request's head is not the job's to merge"
    assert [s.act for s in got["unheld-pull-requests"]] == [stage_job_tick.MERGING], "the job is read as unread"


def test_a_job_whose_teams_flow_is_not_read_is_left_unmerged(store):
    a_merging_job(store, team="t")
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []
    rows = [{"number": 4, "state": "open", "head": "f" * 40}]
    got = a_run(store, [], rows=rows, docs={"other": FLOW}, gate_land=a_gate_land(gated, landed))
    assert gated == [] and landed == [], "a job whose team's flow is not read this pass is left as it is"
    assert stage_job_tick.MERGING not in [s.act for s in got["unheld-pull-requests"] or ()]
    assert store.job(stage_job.key_of("unheld-pull-requests", 4))["waits"] == "merging"


def test_a_seat_whose_pass_failed_gets_no_merge_steps(store, monkeypatch):
    from shiftlead import stage_job_pass

    a_merging_job(store)
    real = stage_job_pass.seat_pass

    def seat_pass(store_, seat, *a: Any, **k: Any) -> Any:
        if seat == "unheld-pull-requests":
            raise RuntimeError("this seat's pass failed")
        return real(store_, seat, *a, **k)

    monkeypatch.setattr(stage_job_pass, "seat_pass", seat_pass)
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []
    rows = [{"number": 4, "state": "open", "head": "f" * 40}]
    got = a_run(store, [], rows=rows, gate_land=a_gate_land(gated, landed))
    assert landed == [(4, "f" * 40)], "the merge still runs"
    assert got["unheld-pull-requests"] is None, "a seat whose pass failed stays None, its merge steps not added"
    assert got["board-answers"] is not None


# rule 13's reading of each decided line's job (design §4.9e *Rule 13*, TD-2539)

LINE = {"id": "board:1a2b3c4d"}


def facts(**over: Any) -> Any:
    from shiftlead.stage_job_pass import JobFacts

    return JobFacts(
        **{"now": NOW, "live": frozenset({"board-1a2b3c4d"}), "started": ("t",), "docs": {"t": FLOW}, **over}
    )


def rec(line: str = "1a2b3c4d", **over: Any) -> dict[str, Any]:
    return {**stage_job.new_job("board-answers", line, "t", "2026-11-24"), **over}


def waits(records: dict[str, Any], f: Any = None, cannot: Any = None, orders: Any = (LINE,)) -> dict[str, Any]:
    asked: list[int] = []

    def said() -> str | None:
        asked.append(1)
        return cannot

    got = stage_job_tick.board_waits(records, orders, f or facts(), local="h", cannot=said)
    return {"got": got, "asked": len(asked)}


def test_a_line_with_no_record_and_no_started_team_waits_on_a_team():
    got = waits({}, facts(started=()))
    assert got == {"got": {"1a2b3c4d": {"why": "no_team"}}, "asked": 0}


def test_a_line_whose_set_cannot_run_board_answers_says_so_in_the_pages_words():
    words = "default cannot run board answers: no login in its list offers sonnet"
    got = waits({}, cannot=words, orders=(LINE, {"id": "board:00000001"}, {"id": "TD-9"}))
    assert got["got"] == {
        "1a2b3c4d": {"why": "cannot_run", "words": words},
        "00000001": {"why": "cannot_run", "words": words},
    }
    assert got["asked"] == 1  # the set is read once a pass, and only where a line needs it


def test_a_line_waiting_behind_the_seats_running_job_names_that_session():
    from sessionorc.models import Session

    other = rec("00000001", holder="ao-job@h")
    s = Session(id="ao-job", name="job-board-00000001", kind="agent", adapter="shell", dir="/r", state="working")
    f = facts(sessions={"ao-job@h": s})
    got = waits({"board-00000001": other}, f)["got"]
    assert got == {"1a2b3c4d": {"why": "busy", "holder": "ao-job"}}  # the home's own, by its bare id


def test_a_line_with_nothing_in_its_way_has_not_been_started():
    assert waits({})["got"] == {"1a2b3c4d": {"why": "next"}}


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"waits": "person"}, {"why": "person"}),
        ({"waits": "merging"}, {"why": "merging"}),
        ({"holder": "ao-x@node"}, {"why": "held", "holder": "ao-x@node"}),
        ({"closed_at": "2026-11-25T00:00:00Z"}, {"why": "next"}),
    ],
    ids=["on the person", "merging", "held on a node", "closed: no record"],
)
def test_a_lines_record_says_what_its_job_waits_on(over, expected):
    assert waits({"board-1a2b3c4d": rec(**over)}, facts(started=("t",)))["got"] == {"1a2b3c4d": expected}


def test_the_run_fills_the_waits_from_the_records_the_passes_left(store):
    made: list[str] = []
    out: list[Any] = []
    a_run(store, made, waits=out, started=[], may_start=False)
    assert out == [{"1a2b3c4d": {"why": "no_team"}}]


def test_a_run_that_cannot_read_the_job_records_gives_no_reading_never_an_empty_one(store, monkeypatch):
    """Rule 13 keeps its last reading where the records cannot be read (§4.9e *Rule 13*): None, not `{}`."""
    from shiftlead.stagerecord import StateError

    reads: list[int] = []
    jobs = store.seen_jobs

    def flaky() -> Any:
        reads.append(1)
        if len(reads) > 1:  # the passes' own read goes through; the reading's after them fails
            raise StateError("origin could not be read")
        return jobs()

    monkeypatch.setattr(store, "seen_jobs", flaky)
    out: list[Any] = []
    a_run(store, [], waits=out, started=[], may_start=False)
    assert out == [None]


def test_a_record_at_a_review_stage_is_read_neither_against_the_set_nor_the_seats_running_job():
    """A review's session is never held back by the seat's one job and runs on its stage's own model."""
    from sessionorc.models import Session

    other = rec("00000001", holder="ao-job@h")
    s = Session(id="ao-job", name="job-board-00000001", kind="agent", adapter="shell", dir="/r", state="working")
    f = facts(sessions={"ao-job@h": s})
    got = waits({"board-00000001": other, "board-1a2b3c4d": rec(stage="review")}, f, cannot="x cannot run")
    assert got == {"got": {"1a2b3c4d": {"why": "review"}}, "asked": 0}
    assert waits({"board-1a2b3c4d": rec(stage="review")}, facts(started=()))["got"] == {"1a2b3c4d": {"why": "no_team"}}


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"seats": [{"key": "tech-lead", "cannot_run": "x"}, {"key": "board-answers", "cannot_run": "w"}]}, "w"),
        ({"seats": [{"key": "board-answers", "cannot_run": None}]}, None),
        (RuntimeError("down"), None),
    ],
    ids=["cannot run", "can run", "read failed"],
)
def test_the_sets_cannot_run_words_are_the_board_answers_rows(monkeypatch, reply, expected):
    from shiftlead import stage_tick

    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: {})
    asked: list[dict[str, Any]] = []

    def call(method: str, **kw: Any) -> Any:
        asked.append({"method": method, **kw})
        if isinstance(reply, Exception):
            raise reply
        return reply

    assert stage_tick.board_cannot_run(call, "r") == expected
    assert asked == [{"method": "builtins_show", "set": "default"}]


def test_a_job_that_launches_on_a_node_reads_the_sets_words_there(monkeypatch):
    """§4.9d *Where a seat's session launches* (TD-2769): the first started team's host is where the job runs."""
    from shiftlead import stage_tick

    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: {})
    row = {"key": "board-answers", "cannot_run": "home words", "node_cannot_run": {"box": "box words"}}

    def read(host):
        return stage_tick.board_cannot_run(lambda *_a, **_k: {"seats": [row], "order": ["t:a"]}, "r", host, "home")

    assert (read("box"), read("other"), read("home"), read("")) == ("box words", None, "home words", "home words")


def test_a_set_with_an_empty_list_says_so_for_a_job_on_a_node_too(monkeypatch):
    """An empty list is the set's own reading, on no node's line, and nothing starts on it there either (TD-2769): the
    reply is `builtins_view`'s own."""
    from shiftlead import stage_tick, team_show

    doc = {
        "cut_over": True,
        "teams": {"t": {"repo": "r", "host": "box", "flow": "build", "logins": ["claude-code:grind"]}},
        "builtins": {"default": {"logins": []}},
    }
    shown = team_show.builtins_view(name="default", doc=doc, rows={}, roots=["/x/r"], director=False, here="home")
    seat = next(s for s in shown["seats"] if s["key"] == "board-answers")
    assert (shown["nodes"], shown["order"], seat["node_cannot_run"]) == (["box"], [], {})

    monkeypatch.setattr(stage_tick.settings_mod, "read", lambda: doc)
    said = stage_tick.board_cannot_run(lambda *_a, **_k: shown, "r", "box", "home")
    assert said == "default cannot run board answers: its login list is empty"


# -- what each open pull request's work waits on (§6 rule 13, TD-3152) -----------------------------------------------

AT = "2026-11-25T08:00:00Z"
TWO = {**FLOW, "audits": [{"name": "docs", "fixes": {"paths": ["docs/*"], "to": "build"}}]}


def staged(tid: str = "TD-7", pr: int | None = 5, **over: Any) -> dict[str, Any]:
    base = {"id": tid, "team": "t", "stage": "build", "pr": pr, "waits": None, "holder": None, "entered_at": AT}
    return {**base, "history": [], **over}


def red_job(n: int = 5, **over: Any) -> dict[str, Any]:
    return {**stage_job.new_job("unheld-pull-requests", n, "t", AT), **over}


def pr_waits(
    records: Any = (), jobs: Any = (), audits: Any = None, f: Any = None, limits: Any = None, **over: Any
) -> dict[str, Any]:
    from shiftlead import stage_size

    return stage_job_tick.pr_waits(
        {r["id"]: r for r in records},
        {r["id"]: r for r in jobs},
        audits or {},
        f or facts(docs={"t": TWO}),
        **{
            "limits": {"t": stage_size.limits(limits)},
            "local": "h",
            "cannot": lambda: None,
            "team_cannot": lambda _team: None,
            **over,
        },
    )


def why(got: dict[str, Any], n: int = 5) -> Any:
    return got[str(n)]["why"]


def held_start(ref: str, scope: str = "team:t") -> dict[str, Any]:
    return {"ref": ref, "scope": scope, "room": {"host": "h"}}


def red_order(n: int = 5) -> dict[str, Any]:
    return {"id": f"pr:{n}", "pr": n, "pr_order": True, "red_since": "2026-11-20"}


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"waits": "person"}, {"why": "person"}),
        ({"holder": "ao-x@h"}, {"why": "held", "holder": "ao-x", "ref": "TD-7"}),
        ({"holder": "ao-x@node"}, {"why": "held", "holder": "ao-x@node", "ref": "TD-7"}),
        ({"waits": "merging"}, {"why": "merging"}),
        ({"waits": "parts"}, {"why": "parts"}),
        ({}, {"why": "next"}),
        ({"team": "other"}, {"why": "stopped", "team": "other"}),
    ],
    ids=["person", "held here", "held on a node", "merging", "parts", "nothing", "team not started"],
)
def test_a_stage_records_pull_request_says_what_it_waits_on(over, expected):
    history = [{"at": "2026-11-25T09:00:00Z"}, {"at": "2026-11-25T10:00:00Z"}]
    got = pr_waits([staged(history=history, **over)])
    base = {"by": "stage", "entry": "TD-7", "stage": "build", "at": [AT, "2026-11-25T10:00:00Z"]}
    assert got == {"5": {**base, **expected}}
    assert pr_waits([staged(closed_at=AT, **over)]) == {}, "a closed record carries nothing"


def test_a_team_that_cannot_run_says_so_once_in_the_team_pages_words():
    asked: list[str] = []

    def cannot(team: str) -> str:
        asked.append(team)
        return "t cannot run build: its login list is empty"

    got = pr_waits([staged(), staged("TD-8", 6)], team_cannot=cannot)
    assert got["5"]["words"] == got["6"]["words"] == "t cannot run build: its login list is empty"
    assert why(got) == "cannot_run" and asked == ["t"]


def test_one_whose_stage_is_at_its_number_waits_behind_that_stages_holders():
    ahead = [staged("TD-9", 9, holder="ao-b@h"), staged("TD-8", None, holder="ao-a@h")]
    other = staged("TD-6", 6, stage="review", holder="ao-c@h")
    got = pr_waits([staged(), *ahead, other], limits={"at_once": {"build": 2}})
    assert got["5"]["why"] == "queued"
    assert got["5"]["holders"] == [{"holder": "ao-a", "entry": "TD-8"}, {"holder": "ao-b", "entry": "TD-9", "pr": 9}]
    assert why(pr_waits([staged(), *ahead, other], limits={"at_once": {"build": 3}})) == "next"


def test_one_whose_team_is_at_its_most_waits_behind_every_session_of_it():
    run = {"started_at": AT, "holder": "ao-aud@h"}
    other = staged("TD-6", 6, stage="review", holder="ao-c@h")
    got = pr_waits([staged(), other], audits={("t", "docs"): run}, limits={"most": 2})
    assert got["5"]["why"] == "queued"
    assert got["5"]["holders"] == [
        {"holder": "ao-aud", "ref": "audit:t/docs"},
        {"holder": "ao-c", "entry": "TD-6", "pr": 6},
    ]
    assert why(pr_waits([staged(), other], audits={("t", "docs"): run}, limits={"most": 3})) == "next"


@pytest.mark.parametrize(
    ("held", "limits"),
    [
        ([held_start("TD-7")], {}),
        ([held_start("TD-8")], {}),
        ([held_start("TD-30")], {}),
        ([held_start("TD-6")], {"most": 1}),
        ([held_start("audit:t/docs", "audits:t")], {"most": 1}),
    ],
    ids=["its own", "its stage's one place", "a new entry's", "the team's, another stage", "the team's, an audit"],
)
def test_one_behind_a_start_held_for_room_reads_room(held, limits):
    records = [staged(), staged("TD-8", None), staged("TD-6", None, stage="review")]
    got = pr_waits(records, held=held, limits=limits, entries=[{"id": "TD-30", "kind": "build"}])
    assert why(got) == "room"
    assert why(pr_waits(records, held=[held_start("TD-6")], limits=limits or {"most": 9})) == (
        "room" if limits else "next"
    )


def test_a_jobs_pull_request_reads_the_seats_reasons():
    assert pr_waits(jobs=[red_job()])["5"] == {"by": "job", "why": "next", "seat": "unheld-pull-requests", "at": [AT]}
    got = pr_waits(jobs=[red_job(holder="ao-j@h")])["5"]
    assert (got["why"], got["holder"], got["ref"]) == ("held", "ao-j", "pr:5")
    assert why(pr_waits(jobs=[red_job(waits="person")])) == "person"
    assert why(pr_waits(jobs=[red_job(waits="merging")])) == "merging"
    assert why(pr_waits(jobs=[red_job()], f=facts(started=()))) == "no_team"
    assert why(pr_waits(jobs=[red_job(stage="review")])) == "review"
    got = pr_waits(jobs=[red_job()], cannot=lambda: "default cannot run it")["5"]
    assert got["why"] == "cannot_run" and got["words"] == "default cannot run it"
    assert pr_waits(jobs=[red_job(closed_at=AT)]) == {}


def test_a_red_one_behind_the_seats_one_job_is_queued_its_record_written_or_not():
    running = red_job(4, holder="ao-j@h")
    got = pr_waits(jobs=[running, red_job()], orders=[red_order(6)])
    want = [{"holder": "ao-j", "pr": 4}]
    assert got["5"]["why"] == "queued" and got["5"]["holders"] == want
    assert got["6"] == {"why": "queued", "holders": want}, "an order with no record is carried by none"
    reviewing = red_job(4, holder="ao-j@h", stage="review")
    assert why(pr_waits(jobs=[reviewing, red_job()])) == "next", "a review's session holds none of the seat's place"


def test_a_job_whose_start_was_held_for_room_or_that_waits_behind_one_reads_room():
    held = [held_start("job:unheld-pull-requests/pr-5", "jobs:unheld-pull-requests")]
    got = pr_waits(jobs=[red_job(), red_job(6)], held=held)
    assert (why(got), why(got, 6)) == ("room", "room")
    assert why(pr_waits(jobs=[red_job(stage="review")], held=held)) == "room"
    got = pr_waits(jobs=[red_job(stage="review"), red_job(6)], held=held)
    assert why(got, 6) == "next", "a review's start takes none of the seat's place"


def test_an_audits_filing_reads_merging_and_its_fix_branch_the_runs_holder():
    from shiftlead import stage_audit

    run = {"started_at": AT, "holder": "ao-aud@h", "filing": 5, "filing_merge": {"since": "2026-11-25T09:00:00Z"}}
    branch = stage_audit.fix_branch("t", "docs", AT)
    f = facts(docs={"t": TWO}, rows=({"number": 6, "state": "open", "branch": branch},))
    got = pr_waits(audits={("t", "docs"): run}, f=f)
    assert got["5"] == {"by": "audit", "why": "merging", "at": [AT, "2026-11-25T09:00:00Z"]}
    assert got["6"] == {"by": "audit", "why": "held", "holder": "ao-aud", "ref": "audit:t/docs", "at": [AT]}
    ended = {k: v for k, v in run.items() if k not in ("holder", "filing_merge")}
    assert pr_waits(audits={("t", "docs"): ended}, f=f) == {}, "once neither holds it carries it no longer"


def test_a_board_answers_jobs_pull_request_is_named_as_that_and_a_stage_record_comes_first():
    answers = {**rec(), "pr": 5}
    assert pr_waits([staged()], [answers]) == {"5": {"why": "board"}}
    assert pr_waits([staged()], [red_job()])["5"]["by"] == "stage"


def test_a_pickable_entrys_pull_request_waits_at_its_way_in_stage_and_for_a_started_team_alone():
    row = {"number": 5, "state": "open", "branch": "td-7-thing", "title": "x", "filing": False, "head": "a"}
    row["filing_head"] = "a"
    entries = [{"id": "TD-7", "kind": "build", "owner": "grinder", "pickable": "yes"}]
    f = facts(docs={"t": TWO}, rows=(row,))
    assert pr_waits(f=f, entries=entries) == {"5": {"offer": "TD-7", "why": "next"}}
    ahead = staged("TD-8", 8, holder="ao-a@h")
    got = pr_waits([ahead], f=f, entries=entries)["5"]
    assert got["why"] == "queued" and got["holders"] == [{"holder": "ao-a", "entry": "TD-8", "pr": 8}]
    assert why(pr_waits(f=f, entries=entries, held=[held_start("TD-7")])) == "room"
    assert pr_waits(f=facts(started=(), rows=(row,)), entries=entries) == {}, "with no team started it is nobody's"
    got = pr_waits(f=facts(started=(), rows=(row,)), entries=entries, orders=[red_order()])
    assert got == {"5": {"why": "no_team"}}, "and a red one the seat has an order for is the seat's"


def test_the_run_passes_an_only_when_stage_and_merges_the_job_the_same_tick(store, monkeypatch):
    """TD-3508: the tick hands the jobs' pass the repo and its protected files."""
    flow = {
        "stages": [
            {"name": "build", "does": "build", "takes": "other", "work-pushed": "protected read"},
            {"name": "protected read", "does": "review", "only-when": "protected-files", "ship": "merge"},
        ]
    }
    monkeypatch.setattr(stage_fetch, "files_at", lambda *_: ["docs/a.md"])
    record = stage_job.new_job("unheld-pull-requests", 4, "t", "2026-11-20")
    store.put_job({**record, "stage": "protected-read", "pr": 4}, "test")
    gated: list[tuple[int, str]] = []
    landed: list[tuple[int, str]] = []
    started: list[str] = []
    a_run(
        store,
        started,
        orders=[],
        docs={"t": flow},
        rows=[{"number": 4, "state": "open", "head": "abc"}],
        root=store.root,
        protected=["src/**"],
        gate_land=a_gate_land(gated, landed),
    )
    assert started == [] and gated == [(4, "abc")] and landed == [(4, "abc")]


@pytest.mark.parametrize(
    ("row", "on", "words"),
    [
        ({"blocked_by": ["decision (Paul)"]}, "person", "TD-7 waits on your decision"),
        ({"blocked_by": ["decision (techlead)"]}, "decision", "TD-7 waits on decision (techlead)"),
        ({"gates": {"until": ["2026-12-26"], "events": []}}, "until", "TD-7 waits until 2026-12-26"),
        ({"gates": {"until": [], "events": [{"name": "live"}]}}, "event", "TD-7 waits on event (live)"),
    ],
    ids=["the person", "another", "a date", "an event"],
)
@pytest.mark.parametrize("team", ["t", "other"], ids=["started", "not started"])
def test_a_record_with_no_holder_whose_entry_waits_reads_gate(row, on, words, team):
    entries = [{"id": "TD-7", "kind": "build", **row}]
    got = pr_waits([staged(team=team)], entries=entries, person="paul")["5"]
    assert (got["why"], got["on"], got["words"]) == ("gate", on, words)
    held_one = pr_waits([staged(holder="ao-x@h")], entries=entries, person="paul")["5"]
    assert held_one["why"] == "held", "a session at work on it is read as today"
    assert why(pr_waits([staged(waits="merging")], entries=entries, person="paul")) == "merging"


def test_a_record_behind_an_entry_reads_gate_on_entry_until_its_answer_went_past_it():
    """§4.4 and §6 rule 13 (TD-3768): so rule 13 draws no stuck row and no order is made."""
    entries = [{"id": "TD-7", "kind": "build", "blocked_by": ["TD-3507"]}]
    got = pr_waits([staged()], entries=entries, person="paul")["5"]
    assert (got["why"], got["on"], got["words"]) == ("gate", "entry", "TD-7 waits for TD-3507")
    assert why(pr_waits([staged(answer_over=["TD-3507"])], entries=entries, person="paul")) != "gate"
    assert why(pr_waits([staged(holder="ao-x@h")], entries=entries, person="paul")) == "held"
    assert why(pr_waits([staged(waits="merging")], entries=entries, person="paul")) == "merging"
