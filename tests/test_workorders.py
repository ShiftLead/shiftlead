"""Work orders (design §4.4 *Board write-back*, §6 rules 6 and 8, TD-380; built — TD-384): the
board's open decided lines, read in-process through ledgerboard (TD-585), as `board:<key>` in the lanes."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from _v3board import load as load_board  # noqa: E402 — tests/ is on the path
from _v3board import ref_of, write_board  # noqa: E402

from sessionorc import ledger as ledger_mod
from sessionorc import reports, workorders
from sessionorc.models import Session

FORMAT = (
    "Format: `- [ ] YYYY-MM-DD (session <first-8-of-session-uuid> on <host>, or n/a) — what's needed."
    " Context: TD-NNN / PR #N / branch. Due: YYYY-MM-DD.`"
)
DECIDED = (
    "- [ ] decide 2026-10-01 (session grinder-ao-1 on kmaster) — **Keep the nightly backup?** Two copies"
    " cost space. Context: TD-777. Due: 2026-10-02. Answers: keep | drop. Decided: keep (2026-10-03)."
)
OPEN = "- [ ] act 2026-10-01 (session n/a) — **Rotate the token.** Context: TD-778. Due: 2026-10-02."
FYI = "- [ ] fyi 2026-10-01 (session n/a) — **The mirror moved.** Due: 2026-10-02. Decided: seen (2026-10-03)."


def _text(*lines: str) -> str:
    return "\n".join(["# User Attention Board", "", FORMAT, "", "## Needs the user", "", *lines, ""])


def _repo(tmp_path: Path, *lines: str) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)  # no `scripts/`: a repo with a board needs no agent-cadence
    write_board(root, _text(*lines))  # a v3 board: the directory and its stub (ledgerboard v3.0, TD-1881)
    return root


def _drop(root: Path, line: str) -> None:
    """Remove `line`'s item file from the v3 board under `root`, as a close's move out of the directory reads."""
    (path,) = (root / "docs" / "user_attention").glob(f"*-{ref_of(line).removeprefix('board:')}.md")
    path.unlink()


@pytest.mark.unit
def test_a_decided_line_is_a_work_order_and_an_open_or_fyi_line_is_not(tmp_path):
    got = workorders.read(_repo(tmp_path, DECIDED, OPEN, FYI), fetch=False)
    assert "error" not in got
    (o,) = got["orders"]
    assert workorders.is_work_order(o["id"]) and o["title"] == "Keep the nightly backup?"
    assert o["decided"] == {"text": "keep", "date": "2026-10-03"} and "TD-777" in o["refs"]
    e = workorders.entry(o)
    assert (e["priority"], e["for_page"], e["pickable"], e["work_order"]) == ("High", "pickable", "yes", True)


@pytest.mark.unit
def test_the_key_survives_a_snooze_a_reply_and_the_decide_and_is_ledgerboards_item_key(tmp_path):
    """`board:<8 hex>` is the item id's nonce (v3.0, TD-1881), which a split v2 item takes from the first eight hex
    of a sha256 of the line's `item_key()` — ledgerboard's — so a reference persisted before the split names the
    same item."""
    import hashlib

    from sessionorc import ledgerboard

    first = workorders.read(_repo(tmp_path / "a", DECIDED), fetch=False)["orders"][0]["id"]
    moved = DECIDED.replace("Due: 2026-10-02", "Due: 2026-10-09").replace(
        ". Answers:", " — paul, 2026-10-03: keep both. Answers:"
    )
    again = workorders.read(_repo(tmp_path / "b", moved), fetch=False)["orders"][0]["id"]
    assert first == again
    other = workorders.read(_repo(tmp_path / "c", DECIDED.replace("nightly", "weekly")), fetch=False)
    assert other["orders"][0]["id"] != first
    assert first == "board:" + hashlib.sha256(ledgerboard.item_key(DECIDED).encode()).hexdigest()[:8]


@pytest.mark.unit
def test_no_board_is_no_work_orders_and_a_board_that_will_not_read_says_so(tmp_path):
    assert workorders.read(tmp_path, fetch=False) == {"orders": []}
    root = _repo(tmp_path, DECIDED)
    readme = root / "docs" / "user_attention" / "README.md"  # a board newer than this ledgerboard reads (v3.0)
    readme.write_text(readme.read_text().replace("Ledgerboard: 3", "Ledgerboard: 4"))
    got = workorders.read(root, fetch=False)
    assert set(got) == {"error"} and got["error"].startswith(f"{root / 'docs' / 'user_attention.md'} could not be read")
    assert "declares Ledgerboard: 4" in got["error"]
    (root / "docs" / "user_attention").rename(root / "docs" / "elsewhere")  # a stub whose directory is gone
    got = workorders.read(root, fetch=False)
    assert set(got) == {"error"} and "its directory, user_attention/, is missing" in got["error"]


@pytest.mark.unit
def test_a_work_order_is_in_every_free_pick_lane_whatever_its_owner_words_and_in_no_other():
    e = workorders.entry({"id": "board:0123abcd", "title": "t", "decided": {"text": "keep", "date": "2026-10-03"}})
    assert ledger_mod.lane_matches(["free-pick"], e)
    assert ledger_mod.lane_matches(["free-pick", "owner:grinder"], e)
    assert not ledger_mod.lane_matches(["design-first"], e)
    assert not ledger_mod.lane_matches(["owner:grinder"], e)
    assert not ledger_mod.lane_matches(["free-pick"], {**e, "pickable": "no"})


@pytest.mark.unit
def test_rule_eight_counts_a_work_order_as_a_gain():
    from sessionorc import work as work_mod

    m = Session(id="ao-g1", name="g1", kind="interactive", adapter="shell", dir="/tmp", lane=["free-pick"])
    m.lane_seen = {"at": "2026-10-07T00:00:00Z", "ids": ["TD-001"]}
    order = workorders.entry({"id": "board:0123abcd", "title": "t"})
    assert work_mod.gained(m, [{"id": "TD-001", "pickable": "yes", "kind": "build"}, order]) == ["board:0123abcd"]


@pytest.mark.unit
def test_the_fetch_read_falls_back_to_a_plain_one(tmp_path, monkeypatch):
    """No origin to fetch (a scratch repo): the fetch fails, the checkout's board is read, and the
    line is listed either way."""
    root = _repo(tmp_path, DECIDED)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    assert len(workorders.read(root)["orders"]) == 1
    (b,) = workorders.read_boards(root)["boards"]
    assert b["fetch_case"] == "skipped" and b["fetch_note"].startswith("fetch skipped (")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("stop", "why"),
    [
        (lambda argv, t: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, t)), "timeout"),
        (lambda argv, t: subprocess.CompletedProcess(argv, 2, b"", b"fatal: no remote\n"), "fatal: no remote"),
    ],
)
def test_a_stopped_fetch_marks_the_checkouts_board_unreached(tmp_path, monkeypatch, stop, why):
    """TD-626: the fetch stopped at our bound, or failed, and the checkout's board is read with
    *fetch skipped (<why>)* on it, so the Inbox draws *origin could not be reached*."""
    from shiftlead.ui.inbox import origin_note

    real = workorders._git

    def git(root, args, timeout):
        return stop(args, timeout) if args[0] == "fetch" else real(root, args, timeout)

    monkeypatch.setattr(workorders, "_git", git)
    got = workorders.read_boards(_repo(tmp_path, DECIDED))
    (b,) = got["boards"]
    assert (b["source"], b["fetch_note"], b["fetch_case"], b["fetch_why"]) == (
        None, f"fetch skipped ({why})", "skipped", why
    )  # fmt: skip
    assert len(b["items"]) == 1
    assert origin_note(b)["text"].startswith(f"origin could not be reached ({why}): showing the checkout's board")
    plain = workorders.read_boards(_repo(tmp_path / "plain", DECIDED), fetch=False)["boards"][0]
    assert not str(plain.get("fetch_note") or "").startswith("fetch skipped")


@pytest.mark.unit
def test_the_repo_reading_lists_them_on_a_full_read_and_keeps_them_between(tmp_path, monkeypatch):
    """`_read_repo` reads the board with the PRs, every `REPOS_EVERY`; a ledger-only re-read keeps
    the last orders, and a failed board read keeps them with the error beside them."""
    from sessionorc import reports
    from sessionorc.agent_tick import TickMixin

    monkeypatch.setattr(reports, "pr_reading", lambda root, now, **kw: {"open": []})
    root = _repo(tmp_path, DECIDED, OPEN)
    full = TickMixin._read_repos([str(root)], {}, {str(root)})[str(root)]
    (o,) = full["work_orders"]["orders"]
    assert o["work_order"] and o["title"] == "Keep the nightly backup?"
    again = TickMixin._read_repos([str(root)], {str(root): full}, set())[str(root)]
    assert again["work_orders"] == full["work_orders"]
    monkeypatch.setattr(workorders, "read_boards", lambda root, **kw: {"error": "the reader failed"})
    failed = TickMixin._read_repos([str(root)], {str(root): full}, {str(root)})[str(root)]
    assert failed["work_orders"]["orders"] == full["work_orders"]["orders"]
    assert failed["work_orders"]["error"] == "the reader failed"


@pytest.mark.unit
def test_a_plain_read_runs_nothing_and_writes_nothing_into_the_checkout(tmp_path, monkeypatch):
    """TD-585: the board is parsed in-process by the vendored ledgerboard — a plain read starts no
    process (no agent-cadence script, no git) and leaves the checkout as it was (TD-386's gate)."""
    root = _repo(tmp_path, DECIDED)
    before = sorted(p.relative_to(root) for p in root.rglob("*"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail(f"a process was started: {a}"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"a process was run: {a}"))
    assert workorders.read(root, fetch=False)["orders"]
    assert sorted(p.relative_to(root) for p in root.rglob("*")) == before


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.mark.unit
def test_the_default_branch_is_origin_heads_then_init_default_branch_then_main(tmp_path):
    """The branch the board is compared against: origin/HEAD's target; with none, `init.defaultBranch`
    where origin has it; else `main` or `master`, else `main` (review of TD-585 slice 3)."""
    origin, seed, clone = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "clone"
    _git("init", "-q", "--bare", "-b", "trunk", str(origin), cwd=tmp_path)
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    _git("checkout", "-q", "-b", "trunk", cwd=seed)
    _git("commit", "-q", "--allow-empty", "-m", "first", cwd=seed)
    _git("push", "-q", "origin", "trunk", cwd=seed)
    _git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    assert workorders.default_branch(clone) == "trunk"  # origin/HEAD, set by the clone
    _git("remote", "set-head", "origin", "-d", cwd=clone)
    assert workorders.default_branch(clone) == "main"  # nothing names it, and origin has no main
    _git("config", "init.defaultBranch", "trunk", cwd=clone)
    assert workorders.default_branch(clone) == "trunk"


@pytest.mark.unit
def test_each_case_of_the_read_against_origin(tmp_path):
    """§4.5 screen 6 *Boards are read against origin* (TD-585): the checkout's board against
    `origin/<default>` and their merge-base's, real git — *matches*; *behind*, origin's copy read and
    named as the source; *local*; *both*; *none* for an origin with no board — each case a word
    (`fetch_case`), which the Inbox's origin note reads, and a sentence for people."""
    from shiftlead.ui.inbox import origin_case

    origin, seed, clone = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "clone"
    _git("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    (seed / "README").write_text("x\n")
    _git("add", "-A", cwd=seed)
    _git("commit", "-qm", "first", cwd=seed)
    _git("push", "-q", "origin", "main", cwd=seed)
    _git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    board = write_board(clone, f"{OPEN}\n")  # a v3 board: compared as its directory, file by file (TD-1881)

    def case():
        (b,) = workorders.read_boards(clone)["boards"]
        return b["fetch_case"], origin_case(b["source"] or "", b["fetch_case"]), b

    assert case()[:2] == ("none", None)
    write_board(seed, f"{OPEN}\n")
    _git("add", "-A", cwd=seed)
    _git("commit", "-qm", "board", cwd=seed)
    _git("push", "-q", "origin", "main", cwd=seed)
    import shutil

    shutil.rmtree(clone / "docs")
    _git("pull", "-q", "origin", "main", cwd=clone)
    assert case()[:2] == ("matches", None)
    write_board(seed, f"{OPEN}\n{DECIDED}\n")  # one more item's file: the directory differs, no file's text
    _git("add", "-A", cwd=seed)
    _git("commit", "-qm", "a decided line", cwd=seed)
    _git("push", "-q", "origin", "main", cwd=seed)
    got, note, b = case()
    assert (got, note, b["source"]) == ("behind", "behind", "origin/main")
    assert [it["at"] for it in b["items"]] == [1, 2] and ref_of(DECIDED) in [it["key"] for it in b["items"]]
    _git("pull", "-q", "origin", "main", cwd=clone)
    write_board(clone, f"{OPEN}\n{DECIDED}\n{FYI}\n")
    assert case()[:2] == ("local", "local")
    write_board(seed, f"{OPEN}\n{DECIDED}\n- [ ] act 2026-10-02 (session n/a) — **Another.** Due: 2026-10-03.\n")
    _git("add", "-A", cwd=seed)
    _git("commit", "-qm", "another", cwd=seed)
    _git("push", "-q", "origin", "main", cwd=seed)
    got, note, b = case()
    assert (got, note, b["source"]) == ("both", "both", None)
    assert sorted(it["text"].split("**")[1] for it in b["items"]) == [
        "Keep the nightly backup?",
        "Rotate the token.",
        "The mirror moved.",
    ]  # the checkout's
    # a file moved inside the directory alone (an item closed into the archive) is a difference too
    _git("checkout", "-q", "--", ".", cwd=clone)
    _git("clean", "-qfd", cwd=clone)
    _git("pull", "-q", "origin", "main", cwd=clone)
    assert case()[0] == "matches"
    item = next((clone / "docs" / "user_attention").glob("2026-10-02-*.md"))
    (clone / "docs" / "user_attention" / "archive").mkdir(exist_ok=True)
    item.rename(clone / "docs" / "user_attention" / "archive" / item.name)
    assert case()[0] == "local"
    # the write-back's tree: read as the checkout's board read from origin, no fetch
    tree = write_board(tmp_path / "tree", f"{OPEN}\n")
    (b,) = workorders.read_boards(clone, board=tree)["boards"]
    assert (b["board"], b["source"], b["fetch_case"], len(b["items"])) == (str(board), "origin", "behind", 1)


@pytest.mark.unit
def test_every_line_has_an_id_that_a_snooze_a_reply_a_decide_and_a_close_keep_and_a_reword_changes(tmp_path):
    """§4.4 *A board line's id* (TD-603, TD-607; ledgerboard v3.0, TD-1881): every board item, decided or not, has
    its reference, the id's nonce — the same before and after each tool's edit (a split v2 line keeps its key's
    hex through a snooze, a reply, a decide and a close), and another after a reword. `show` finds the item by it,
    open or closed (the archive read before reporting none), with the reader's detail block, and is None for a
    reference no item holds."""
    root = _repo(tmp_path, OPEN, "  more about the token", "  - not an item, the block's own list", DECIDED)
    key = ref_of(OPEN)
    assert workorders.is_work_order(key)
    edits = (
        OPEN.replace("Due: 2026-10-02.", "Due: 2026-10-02. Hide until: 2026-10-09."),
        OPEN + " — paul, 2026-10-03: soon",
        OPEN + " Decided: have a session do it (2026-10-03).",
        OPEN.replace("- [ ]", "- [x]") + " Closed: 2026-10-04.",
    )
    assert {ref_of(e) for e in edits} == {key}
    assert ref_of(OPEN.replace("Rotate", "Revoke")) != key  # a reword is a new item
    (it,) = [x for x in load_board(root).items if workorders.ref_of(x) == key]
    assert workorders.find(load_board(root), key).id == it.id
    got = workorders.show(root, key, fetch=False)
    assert got == {
        "key": key,
        "id": it.id,
        "path": f"{it.id}.md",
        "text": "**Rotate the token.**",
        "detail": ["more about the token", "- not an item, the block's own list"],
        "open": True,
        "source": "checkout",
    }
    write_board(root, _text(DECIDED), archive=edits[3] + "\n")
    closed = workorders.show(root, key, fetch=False)
    assert closed is not None and closed["open"] is False and closed["path"].startswith("archive/2026-10/")
    assert workorders.show(root, "board:00000000", fetch=False) is None
    assert workorders.find(load_board(root), "TD-1") is None  # no reference at all


@pytest.mark.unit
def test_ao_board_show_finds_a_line_by_its_id_and_refuses_one_no_line_holds(tmp_path, monkeypatch, capsys):
    """§4.7 `ao board show <board:key>` (TD-607): from the repo this directory is in, the line's
    number, text and detail block — `--json` `{key, line, text, detail, open, source}` — from the
    host agent's `boards` reading (§4.4 *The boards*, TD-615), else the checkout's file, where a
    closed line is; an id no line holds is *no line … — reworded or closed*, exit 1, and a word that
    is not an id exit 2. Read-only: `ao` runs no reader and fetches nothing."""
    import json

    from shiftlead import cli

    root = _repo(tmp_path, OPEN, "  more about the token")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    monkeypatch.chdir(root)
    repos = {str(root): {"root": str(root), "boards": workorders.read_boards(root, fetch=False)}}
    monkeypatch.setattr(cli, "call_sync", lambda method, **k: repos if method == "repos" else pytest.fail(method))
    real_run = subprocess.run

    def run(argv, *a, **k):  # git finds the checkout; no fetch is run
        assert "fetch" not in argv, argv
        return real_run(argv, *a, **k)

    monkeypatch.setattr(subprocess, "run", run)
    key = ref_of(OPEN)
    path = f"2026-10-01-{key.removeprefix('board:')}.md"
    assert cli.main(["board", "show", key, "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["key"] == key and got["path"] == path and got["detail"] == ["more about the token"]
    assert got["open"] is True and got["source"] == "checkout"
    assert cli.main(["board", "show", key]) == 0
    out = capsys.readouterr().out
    assert f"{key}  docs/user_attention/{path} on checkout" in out and "    more about the token" in out
    assert cli.main(["board", "show", "board:00000000"]) == 1
    assert "no line board:00000000 on the board — reworded or closed" in capsys.readouterr().err
    # read from origin, the reading says so
    repos[str(root)]["boards"]["boards"][0]["source"] = "origin"
    assert cli.main(["board", "show", key, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "origin"
    # a line the reading does not hold — closed since — is the checkout's
    repos[str(root)]["boards"] = {"boards": []}
    write_board(root, _text(), archive=OPEN.replace("- [ ]", "- [x]") + " Closed: 2026-10-04.\n")
    assert cli.main(["board", "show", key, "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["open"] is False and got["path"] == f"archive/2026-10/{path}" and got["source"] == "checkout"
    # the host agent down: the checkout's file still answers (a read is most wanted then)
    from sessionorc.client import AgentUnavailable

    def down(method, **k):
        raise AgentUnavailable("no agent")

    monkeypatch.setattr(cli, "call_sync", down)
    assert cli.main(["board", "show", key, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == f"archive/2026-10/{path}"
    assert cli.main(["board", "show", "TD-607"]) == 2
    assert not (root / "scripts").exists()  # the line is found with no agent-cadence script in the repo


# -- a red PR nobody holds (design §4.4, TD-613) ---------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from sessionorc.models import ProgressEntry  # noqa: E402

HOUR = timedelta(hours=1)
T0 = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)


def _red(n=1573, since=T0, **kw):
    pr = {"number": n, "title": "sync agent-cadence", "url": f"https://github.com/o/r/pull/{n}", "branch": f"b{n}"}
    return {**pr, "author": "a", "checks": "red", "failing": ["test (3.13)"], "red_since": since.isoformat(), **kw}


def _rec(sid="ao-g1", state="idle", **kw):
    return Session(id=sid, name=sid, kind="interactive", adapter="shell", dir="/tmp", state=state, **kw)


@pytest.mark.unit
def test_an_unheld_red_pr_is_an_order_after_orphan_after_and_not_before():
    prs = [_red(), {"number": 9, "branch": "b9", "checks": "green"}, {"number": 8, "checks": "pending"}]
    assert workorders.red_prs(prs, [], T0 + HOUR - timedelta(seconds=1), {}, HOUR) == ([], {}, [])
    orders, told, notes = workorders.red_prs(prs, [], T0 + HOUR, {}, HOUR)
    (o,) = orders
    assert (o["id"], o["priority"], o["pickable"], o["work_order"], o["pr_order"]) == (
        "pr:1573",
        "High",
        "yes",
        True,
        True,
    )
    assert o["title"] == "sync agent-cadence"
    assert o["context"] == "https://github.com/o/r/pull/1573 · test (3.13)"
    assert (told, notes) == ({}, [])
    assert workorders.is_pr_order("pr:1573") and not workorders.is_pr_order("pr:x")
    assert not workorders.is_work_order("pr:1573")  # a board line's id is still `board:` alone
    # a conflicting one names it in its context
    (c,) = workorders.red_prs([_red(failing=[], checks="green", conflicting=True)], [], T0 + HOUR, {}, HOUR)[0]
    assert c["context"].endswith(" · conflicting")


@pytest.mark.unit
def test_a_red_pr_held_by_a_working_record_is_no_order_and_nobody_is_told():
    by_branch = _rec(state="working", git={"branch": "b1573"})
    by_claim = _rec("ao-a", state="working", progress=[ProgressEntry(ref="pr:1573")])
    by_pr = _rec("ao-b", state="working", progress=[ProgressEntry(ref="TD-613", pr=1573, status="done")])
    # a claim whose PR is with its reader keeps it as `review_pr`, not `pr` (TD-150): it holds it (TD-1701)
    by_review = _rec("ao-d", state="working", progress=[ProgressEntry(ref="TD-1556", review_pr=1573)])
    for r in (by_branch, by_claim, by_pr, by_review):
        assert workorders.red_prs([_red()], [r], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    # a holder that is gone, closed or out of work holds nothing
    for gone in (_rec(state="exited", git={"branch": "b1573"}), _rec(git={"branch": "b1573"}, out_of_work={"at": "x"})):
        assert workorders.red_prs([_red()], [gone], T0 + HOUR, {}, HOUR)[0]


@pytest.mark.unit
def test_an_idle_holder_is_told_once_then_after_a_second_bound_the_pr_is_an_order():
    holder = _rec(git={"branch": "b1573"})
    orders, told, notes = workorders.red_prs([_red()], [holder], T0 + HOUR, {}, HOUR)
    assert orders == [] and [(sid, p["number"]) for sid, p in notes] == [("ao-g1", 1573)]
    assert told == {"1573": {"red_since": T0.isoformat(), "at": (T0 + HOUR).isoformat()}}
    assert "PR #1573 has been red since" in workorders.pr_note(notes[0][1])
    assert "test (3.13) — fix it or say why" in workorders.pr_note(notes[0][1])
    # told: no second note, no order before the second bound
    later = workorders.red_prs([_red()], [holder], T0 + 2 * HOUR - timedelta(seconds=1), told, HOUR)
    assert later == ([], told, [])
    orders, kept, notes = workorders.red_prs([_red()], [holder], T0 + 2 * HOUR, told, HOUR)
    assert [o["id"] for o in orders] == ["pr:1573"] and kept == told and notes == []
    # a new red spell (another red_since) starts over: told again
    again = workorders.red_prs([_red(since=T0 + 3 * HOUR)], [holder], T0 + 4 * HOUR, told, HOUR)
    assert again[0] == [] and len(again[2]) == 1
    # green: the memory goes with it
    assert workorders.red_prs([{"number": 1573, "checks": "green"}], [holder], T0 + 2 * HOUR, told, HOUR)[1] == {}


@pytest.mark.unit
def test_a_red_pr_order_is_every_free_pick_lanes():
    """§4.9b *No anchor seat* (TD-757): the grinders' pick list, whatever owner words stand beside it."""
    o = workorders.pr_order(_red())
    assert not ledger_mod.lane_matches(["anchor"], o)
    assert ledger_mod.lane_matches(["free-pick"], o)
    assert ledger_mod.lane_matches(["free-pick", "owner:grinder"], o)
    assert not ledger_mod.lane_matches(["design-first"], o)


def _sync(n=1728, since=T0, checks="green", **kw):
    pr = {"number": n, "title": "sync dev-cadence 517a2b5", "url": f"https://github.com/o/r/pull/{n}"}
    return {**pr, "branch": f"cadence-sync-{n}", "author": "a", "checks": checks, "failing": [], "sync": True,
            "sync_since": since.isoformat(), **kw}  # fmt: skip


@pytest.mark.unit
def test_a_sync_pr_is_an_order_from_the_first_reading_whatever_its_checks_but_pending():
    """TD-684, design §4.4 *A sync PR is the team's at once*: no `ORPHAN_AFTER`, green or red; a
    pending one waits; the reason is the order's `Context` beside the URL."""
    red = _sync(1, checks="red", failing=["test (3.13)"], red_since=T0.isoformat())
    cases = {
        "green": (_sync(2), "green: review and merge it"),
        "red": (red, "test (3.13)"),
        "conflicting": (_sync(3, conflicting=True), "conflicting"),
        "draft": (_sync(4, draft=True), "draft"),
    }
    for word, (pr, reason) in cases.items():
        (o,) = workorders.red_prs([pr], [], T0, {}, HOUR)[0]
        assert (o["id"], o["sync"], o["reason"]) == (f"pr:{pr['number']}", True, reason), word
        assert o["context"] == f"{pr['url']} · {reason}" and o["sync_since"] == T0.isoformat(), word
        assert o["pr_order"] and o["priority"] == "High" and o["pickable"] == "yes", word
    assert workorders.red_prs([_sync(checks="pending")], [], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    # a conflicting one runs no checks, so pending never clears: it is an order at once
    (o,) = workorders.red_prs([_sync(checks="pending", conflicting=True)], [], T0, {}, HOUR)[0]
    assert (o["sync"], o["reason"]) == (True, "conflicting")
    # a cadence-sync branch whose files lack the lock is no sync PR: a green one is never an order
    assert workorders.red_prs([_sync(sync=False)], [], T0 + 3 * HOUR, {}, HOUR)[0] == []
    # sync orders come first, before a red PR's
    orders = workorders.red_prs([_red(since=T0 - HOUR), _sync()], [], T0, {}, HOUR)[0]
    assert [o["id"] for o in orders] == ["pr:1728", "pr:1573"]
    assert "sync" not in orders[1]


@pytest.mark.unit
def test_a_sync_order_carries_the_readings_fork():
    """TD-2165: a fork's sync is still an order, the person's; its row says it is a fork's, so no seat takes it."""
    (fork,) = workorders.red_prs([_sync(5, fork=True)], [], T0, {}, HOUR)[0]
    (own,) = workorders.red_prs([_sync(6)], [], T0, {}, HOUR)[0]
    assert (fork["fork"], own["fork"]) == (True, False)
    assert "fork" not in workorders.pr_order(_red())  # only a sync's row carries it


@pytest.mark.unit
def test_a_held_sync_pr_is_no_order_and_its_idle_holder_is_told_then_passed_over_on_sync_since():
    working = _rec(state="working", git={"branch": "cadence-sync-1728"})
    assert workorders.red_prs([_sync()], [working], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    holder = _rec(progress=[ProgressEntry(ref="pr:1728")])
    assert workorders.red_prs([_sync()], [holder], T0 + HOUR - timedelta(seconds=1), {}, HOUR) == ([], {}, [])
    orders, told, notes = workorders.red_prs([_sync()], [holder], T0 + HOUR, {}, HOUR)
    assert orders == [] and [(sid, p["number"]) for sid, p in notes] == [("ao-g1", 1728)]
    assert told == {"1728": {"red_since": T0.isoformat(), "at": (T0 + HOUR).isoformat()}}
    note = workorders.pr_note(notes[0][1])
    assert note.startswith("sync PR #1728 has been open since") and "green: review and merge it" in note
    assert workorders.red_prs([_sync()], [holder], T0 + 2 * HOUR - timedelta(seconds=1), told, HOUR)[0] == []
    orders, kept, notes = workorders.red_prs([_sync()], [holder], T0 + 2 * HOUR, told, HOUR)
    assert [o["id"] for o in orders] == ["pr:1728"] and orders[0]["sync"] and kept == told and notes == []


@pytest.mark.unit
def test_a_red_draft_is_no_order_held_or_not_and_an_order_once_ready():
    """TD-745, design §4.4 *A draft is no work order*: no order, no note and no told entry for a draft,
    however long it is red; marked ready, it is an order on the next reading."""
    draft = _red(draft=True)
    assert workorders.red_prs([draft], [], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    holder = _rec(git={"branch": "b1573"})  # idle: a ready PR's holder would be told
    assert workorders.red_prs([draft], [holder], T0 + HOUR, {}, HOUR) == ([], {}, [])
    assert workorders.red_prs([draft], [holder], T0 + 2 * HOUR, {}, HOUR) == ([], {}, [])
    assert [o["id"] for o in workorders.red_prs([_red()], [], T0 + 3 * HOUR, {}, HOUR)[0]] == ["pr:1573"]
    # a sync draft is still the sync rule's: an order at once, but a pending one waits as any sync PR does
    assert [o["id"] for o in workorders.red_prs([_sync(draft=True)], [], T0, {}, HOUR)[0]] == ["pr:1728"]
    assert workorders.red_prs([_sync(draft=True, checks="pending")], [], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])


@pytest.mark.unit
def test_a_red_forks_pr_is_no_order_and_no_note_held_or_not():
    """TD-1285, design §4.4 *A fork's PR is no work order*: a stranger's code is never handed to a
    session to run, so a fork's PR red past the bound is no order, and its idle holder is not told."""
    fork = _red(fork=True)
    assert workorders.red_prs([fork], [], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    holder = _rec(git={"branch": "b1573"})
    assert workorders.red_prs([fork], [holder], T0 + HOUR, {}, HOUR) == ([], {}, [])
    assert workorders.red_prs([fork], [holder], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    assert [o["id"] for o in workorders.red_prs([_red(fork=False)], [], T0 + 3 * HOUR, {}, HOUR)[0]] == ["pr:1573"]


OUTSIDE = ("author mallory is not the home's", reports.LOGIN_UNREAD)


@pytest.mark.unit
@pytest.mark.parametrize("why", OUTSIDE)
def test_a_pr_outside_the_orgs_is_no_order_of_any_kind_and_no_note(why):
    """TD-3150, design §4.4 *Another login's PR is no work order either*, *While the home's login is unread*: red past
    the bound, a sync red or green, a lift, a sweep or a filing PR, held or not; the same rows with no `outside` are
    each an order, and a fork's sync stays the person's."""
    later, stamp = T0 + 3 * HOUR, T0.isoformat()
    gate = {"url": "", "title": "", "checks": "green", "failing": [], "head": "h"}
    rows = [
        _red(),
        _sync(2),
        _sync(3, checks="red", failing=["test"], red_since=stamp),
        {**gate, "number": 4, "branch": "lift/TD-7/live", "lift": True, "lift_since": stamp},
        {**gate, "number": 5, "branch": "sweep/2026-12-12", "sweep": "sweep", "sweep_since": stamp},
        {**gate, "number": 6, "branch": "file-it", "filing": True, "filing_head": "h", "created": stamp},
    ]
    kw = {"filing_after": HOUR, "key": []}
    assert len(workorders.red_prs(rows, [], later, {}, HOUR, **kw)[0]) == len(rows)
    for row in rows:
        theirs = {**row, "outside": why}
        assert workorders.red_prs([theirs], [], later, {}, HOUR, **kw) == ([], {}, []), row
        holder = _rec(git={"branch": row["branch"]})
        orders, _, notes = workorders.red_prs([theirs], [holder], later, {}, HOUR, **kw)
        assert (orders, notes) == ([], []), row
    (o,) = workorders.red_prs([_sync(7, fork=True, outside=reports.FORKED)], [], T0, {}, HOUR)[0]
    assert o["sync"] and o["fork"]


@pytest.mark.unit
def test_a_holder_told_before_a_draft_is_not_told_again_once_it_is_ready():
    """The memory of an earlier non-draft spell survives the draft (TD-745): readied within `after` of the
    tell, no second note and no order yet; readied past it, an order at once and still no second note."""
    holder = _rec(git={"branch": "b1573"})
    _, told, notes = workorders.red_prs([_red()], [holder], T0 + HOUR, {}, HOUR)
    assert len(notes) == 1
    assert workorders.red_prs([_red(draft=True)], [holder], T0 + HOUR + HOUR / 2, told, HOUR) == ([], told, [])
    assert workorders.red_prs([_red()], [holder], T0 + 2 * HOUR - timedelta(seconds=1), told, HOUR) == ([], told, [])
    orders, kept, notes = workorders.red_prs([_red()], [holder], T0 + 3 * HOUR, told, HOUR)
    assert [o["id"] for o in orders] == ["pr:1573"] and kept == told and notes == []


@pytest.mark.unit
def test_the_holders_of_a_red_pr_are_named_past_the_bound():
    """TD-652: the reading names each red PR's holders, for the pages' *held by <name>*: a live
    record on its head or with a claim on it, never one that ended or is out of work."""
    on_head = _rec("ao-h", state="working", git={"branch": "b1573"})
    claimed = _rec("ao-c", progress=[ProgressEntry(ref="pr:1573")])
    ended = _rec("ao-e", state="exited", git={"branch": "b1573"})
    out = _rec("ao-o", git={"branch": "b1573"}, out_of_work={"at": "x"})
    recs = [on_head, claimed, ended, out]
    assert workorders.red_holders([_red()], recs, T0 + HOUR, HOUR) == {"1573": ["ao-h", "ao-c"]}
    assert workorders.red_holders([_red()], recs, T0 + HOUR - timedelta(seconds=1), HOUR) == {}  # before the bound
    assert workorders.red_holders([_red()], [ended, out], T0 + HOUR, HOUR) == {}  # nobody's: the order names it
    assert workorders.red_holders([{"number": 9, "checks": "green"}], recs, T0 + HOUR, HOUR) == {}
    naive = _red(since=T0.replace(tzinfo=None))  # a stamp with no offset is UTC
    assert workorders.red_holders([naive], [on_head], T0 + HOUR, HOUR) == {"1573": ["ao-h"]}


async def test_the_home_tells_an_idle_holder_and_lists_an_unheld_red_pr(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    holder = _rec("ao-holder", git={"branch": "b1"}, repo=root, host=agent.host)
    elsewhere = _rec("ao-other", state="working", git={"branch": "b2"}, repo=str(tmp_path / "other"))
    agent.sessions[holder.id] = holder
    agent.sessions[elsewhere.id] = elsewhere
    agent._repos[root] = {"name": "repo", "root": root, "prs": {"open": [_red(1, branch="b1"), _red(2, branch="b2")]}}
    now = T0 + HOUR
    await agent._red_prs(now)
    po = agent._repos[root]["pr_orders"]
    # PR 2's head is a branch of a session in another repo: it holds nothing here
    assert [o["id"] for o in po["orders"]] == ["pr:2"] and set(po["told"]) == {"1"}
    assert po["held"] == {"1": ["ao-holder"]}
    # the page reads the reading's holders and names the one the home found (TD-652)
    from shiftlead import teamrun

    views = [{**s.to_dict(), "state": s.state} for s in (holder, elsewhere)]
    whose = {x["number"]: x["whose"] for x in teamrun.red_prs({**agent._repos[root], "root": root}, views, now)}
    assert whose == {1: "held by ao-holder", 2: "nobody's"}
    (note,) = [e for e in agent.sessions["ao-holder"].inbox if e.from_ == "system"]
    assert note.text.startswith("PR #1 has been red since") and note.uncharged
    await agent._red_prs(now + timedelta(minutes=5))  # once per red spell
    assert len([e for e in agent.sessions["ao-holder"].inbox if e.from_ == "system"]) == 1
    from sessionorc.agent_tick import _orders

    assert [o["id"] for o in _orders(agent._repos[root])] == ["pr:2"]


async def test_an_unserved_repo_has_no_red_pr_order_and_tells_no_holder(agent, tmp_path):
    """TD-1011, design §5 *The seams*: no order in an unserved repo, and no idle holder told."""
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    holder = _rec("ao-holder", git={"branch": "b1"}, repo=root, host=agent.host)
    agent.sessions[holder.id] = holder
    lacks = [{"key": "gate", "words": "unserved: no gate (no scripts/check_cadence.py) — cure"}]
    agent._repos[root] = {
        "name": "repo", "root": root, "prs": {"open": [_red(1, branch="b1"), _red(2, branch="b2")]},
        "seams": {"serve": {"ok": False, "lacks": lacks}},
    }  # fmt: skip
    await agent._red_prs(T0 + HOUR)
    assert not (agent._repos[root].get("pr_orders") or {}).get("orders")
    assert not [e for e in agent.sessions["ao-holder"].inbox if e.from_ == "system"]


async def test_an_unserved_repo_keeps_the_gate_sweeps_orders_alone_as_the_persons(agent, tmp_path):
    """TD-1854, design §4.4 *A PR the gate sweep opens is the team's at once*, §5 *The seams*: in an unserved
    repo the reading keeps the lift and sweep orders, and only those, under `pr_orders.person`, never
    `orders`, so `teamrun.pr_orders` reads none and `person_pr_orders` those; `gate` lists their numbers in
    either repo; a red PR's holder is told nothing there, and its memory is carried as it was. A red PR nobody
    holds, an order in a served repo, is in neither list (TD-1885), and a gate PR's idle holder is told once there,
    its memory kept from this reading."""
    from conftest import park_ticks

    from shiftlead import teamrun

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    holder = _rec("ao-holder", git={"branch": "b1"}, repo=root, host=agent.host)
    lifter = _rec("ao-lifter", git={"branch": "lift/TD-1450/live-2"}, repo=root, host=agent.host)
    agent.sessions[holder.id], agent.sessions[lifter.id] = holder, lifter
    lacks = [{"key": "gate", "words": "unserved: no gate (no scripts/check_cadence.py) — cure"}]
    prs = [_red(1, branch="b1"), _red(2, branch="b2"), _lift(), _lift(1901, name="live-2"), _sweep()]
    told = {"1": {"red_since": "x", "at": "y"}}
    agent._repos[root] = {
        "name": "repo", "root": root, "prs": {"open": prs}, "seams": {"serve": {"ok": False, "lacks": lacks}},
        "pr_orders": {"told": told},
    }  # fmt: skip
    await agent._red_prs(T0 + HOUR)
    got = agent._repos[root]["pr_orders"]
    assert got["orders"] == [] and [o["id"] for o in got["person"]] == ["pr:1900", "pr:1950"]
    assert got["told"].pop("1901") and got["told"] == told  # the lift's holder told, the red PR's memory as it was
    (note,) = [e for e in agent.sessions["ao-lifter"].inbox if e.from_ == "system"]
    assert "#1901" in note.text
    assert got["gate"] == [1900, 1901, 1950]  # its numbers, holders aside
    assert teamrun.pr_orders(agent._repos[root]) == []
    assert [o["id"] for o in teamrun.person_pr_orders(agent._repos[root])] == ["pr:1900", "pr:1950"]
    assert not [e for e in agent.sessions["ao-holder"].inbox if e.from_ == "system"]
    # served, the same PRs are the lanes' orders, the unheld red PR's with them, the person's list empty
    agent._repos[root] = {"name": "repo", "root": root, "prs": {"open": prs}}
    await agent._red_prs(T0 + HOUR)
    got = agent._repos[root]["pr_orders"]
    assert [o["id"] for o in got["orders"]] == ["pr:2", "pr:1900", "pr:1950"] and got["person"] == []
    assert got["gate"] == [1900, 1901, 1950] and teamrun.person_pr_orders(agent._repos[root]) == []


async def test_an_idle_holder_on_a_node_is_told_at_its_address(agent, tmp_path):
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    node = _rec("ao-far", git={"branch": "b1"}, repo=root, host="far")
    agent.remote["far"] = {node.id: node}
    agent._repos[root] = {"name": "repo", "root": root, "prs": {"open": [_red(1, branch="b1")]}}
    await agent._red_prs(T0 + HOUR)
    assert agent._repos[root]["pr_orders"]["orders"] == []
    (note,) = [e for e in node.inbox if e.from_ == "system"]
    assert note.to == ["ao-far@far"] and note.text.startswith("PR #1 has been red")


# -- the boards are the host agent's reading (§4.4 *Each reading has one owner*, TD-615) ---------------


@pytest.mark.unit
def test_the_board_reading_carries_every_item_with_its_id_and_the_orders_are_its_decided_subset(tmp_path):
    root = _repo(tmp_path, DECIDED, OPEN, FYI)
    got = workorders.read_boards(root, fetch=False)
    (b,) = got["boards"]
    assert b["board"] == str(root / workorders.BOARD) and got["today"]
    assert len(b["items"]) == 3 and all(workorders.is_work_order(it["key"]) for it in b["items"])
    assert all(it["detail"] == [] and "due" in it for it in b["items"])  # the reader's own fields, kept
    (o,) = workorders.orders(got)
    assert o["id"] == ref_of(DECIDED) and o["title"] == "Keep the nightly backup?"
    assert workorders.read(root, fetch=False) == {"orders": [o]}


@pytest.mark.unit
def test_a_write_backs_tree_is_read_as_the_checkouts_board_from_origin(tmp_path):
    """After a press the host agent reads its own tree — origin's head, the press landed — named as
    the checkout's board read from origin, so the Inbox draws the press and the *behind* note."""
    root = _repo(tmp_path, DECIDED, OPEN)
    tree = write_board(tmp_path / "tree", f"# User Attention Board\n\n{OPEN}\n")  # the press closed DECIDED
    (b,) = workorders.read_boards(root, fetch=False, board=tree)["boards"]
    assert (b["board"], b["root"], b["label"]) == (str(root / workorders.BOARD), str(root), "repo")
    assert b["source"] == "origin"
    assert [(it["key"], it["text"]) for it in b["items"]] == [(ref_of(OPEN), "**Rotate the token.**")]


@pytest.mark.unit
def test_the_boards_clock_rereads_only_a_moved_board_and_the_full_pass_fetches(tmp_path, monkeypatch):
    """`BOARD_EVERY` reads the checkout plainly, and only when its board's file or the day moved; the
    `REPOS_EVERY` pass reads with the reader's `--fetch`; a failed read keeps the last items and orders
    with the error and its time beside them, and the next tick of the clock reads again."""
    from sessionorc.agent_tick import TickMixin

    root = _repo(tmp_path, DECIDED, OPEN)
    real = workorders.read_boards
    calls: list[bool] = []

    def spy(r, *, fetch=True, board=None, fetched=None):
        calls.append(fetch)
        return real(r, fetch=False, board=board)

    monkeypatch.setattr(workorders, "read_boards", spy)
    bds, wos = TickMixin._read_boards(str(root), {}, False, True, "t1")
    assert calls == [False] and len(bds["boards"][0]["items"]) == 2 and len(wos["orders"]) == 1
    old = {"boards": bds, "work_orders": wos}
    assert TickMixin._read_boards(str(root), old, False, True, "t2") == (bds, wos) and calls == [False]
    assert TickMixin._read_boards(str(root), old, False, False, "t2") == (bds, wos) and calls == [False]
    TickMixin._read_boards(str(root), old, True, False, "t3")
    assert calls == [False, True]  # the full pass, against origin
    _drop(root, OPEN)  # an item's file gone: the board moved, though its stub did not (TD-1881)
    moved, _ = TickMixin._read_boards(str(root), old, False, True, "t4")
    assert calls == [False, True, False] and len(moved["boards"][0]["items"]) == 1

    monkeypatch.setattr(workorders, "read_boards", lambda r, **kw: {"error": "the reader failed"})
    failed, fwos = TickMixin._read_boards(str(root), {"boards": moved, "work_orders": wos}, True, False, "t5")
    assert failed["boards"] == moved["boards"] and (failed["error"], failed["failed_at"]) == ("the reader failed", "t5")
    assert fwos["orders"] == wos["orders"] and fwos["error"] == "the reader failed"
    # the same error on the next tick is the same reading: nothing saved, nothing pushed
    old_failed = {"boards": failed, "work_orders": fwos}
    assert TickMixin._read_boards(str(root), old_failed, False, True, "t5b") == (failed, fwos)
    monkeypatch.setattr(workorders, "read_boards", spy)
    again, _ = TickMixin._read_boards(str(root), {"boards": failed, "work_orders": fwos}, False, True, "t6")
    assert "error" not in again and calls[-1] is False

    # a new day re-reads; a board last read from origin is read against origin again, not the checkout
    yesterday = {**again, "today": "2000-01-01"}
    TickMixin._read_boards(str(root), {"boards": yesterday, "work_orders": wos}, False, True, "t7")
    assert calls[-1] is False
    pulled_not = {**yesterday, "boards": [{**yesterday["boards"][0], "source": "origin"}]}
    TickMixin._read_boards(str(root), {"boards": pulled_not, "work_orders": wos}, False, True, "t8")
    assert calls[-1] is True


@pytest.mark.unit
def test_a_pass_for_the_board_alone_keeps_the_ledger_unread(tmp_path, monkeypatch):
    """`_read_repos` with the board's clock and no ledger due reads the board and leaves the ledger
    as the last reading had it — the 200k-token file is not parsed every minute."""
    from sessionorc import reports
    from sessionorc.agent_tick import TickMixin

    monkeypatch.setattr(reports, "pr_reading", lambda root, now, **kw: {"open": []})
    root = _repo(tmp_path, DECIDED)
    full = TickMixin._read_repos([str(root)], {}, {str(root)})[str(root)]
    assert full["boards"]["boards"][0]["items"]
    monkeypatch.setattr(ledger_mod, "read", lambda *a, **kw: pytest.fail("the ledger was read"))
    _drop(root, DECIDED)
    alone = TickMixin._read_repos([str(root)], {str(root): full}, set(), None, None, set(), True)[str(root)]
    assert alone["ledger"] == full["ledger"]
    assert alone["boards"]["boards"][0]["items"] == [] and alone["work_orders"]["orders"] == []


async def test_a_red_pr_rows_snooze_is_kept_by_repo_and_number(agent):
    """§4.5a *Inbox row: red PR* (TD-618 slice 4): its Snooze ▾ is the attention store's, keyed
    `red_pr:<repo>:<n>` — a PR, not a record."""
    from conftest import park_ticks

    from sessionorc.client import LocalClient

    await park_ticks(agent)
    async with LocalClient() as person:
        got = await person.call("attention_snooze", id="red_pr:samscrape:802", kind="red_pr", until="2030-01-01")
    assert got["row"] == "red_pr:samscrape:802|red_pr" and agent.attention_snoozed[got["row"]] == "2030-01-01"


def _lift(n=1900, name="live", since=T0, checks="green", **kw):
    pr = {"number": n, "title": f"lift TD-1450 event ({name})", "url": f"https://github.com/o/r/pull/{n}"}
    return {**pr, "branch": f"lift/TD-1450/{name}", "author": "a", "checks": checks, "failing": [], "lift": True,
            "lift_since": since.isoformat(), **kw}  # fmt: skip


@pytest.mark.unit
def test_a_lift_pr_is_an_order_from_its_first_reading_whatever_its_checks():
    """TD-1450, design §4.4 *A PR the gate sweep opens is the team's at once*: a `lift/TD-n/live` PR (and
    `live-2`, `live-td5`) is a `pr:` order at once, pending and not_run included, its priority its entry's,
    its `Context` the URL and the gate; a draft, a fork and a decision's head are not (TD-1854: every lift head
    `lift_of` reads is one, `livefoo` and a dateless `until` among them)."""
    prio = {"TD-1450": "medium"}
    for name in ("live", "live-2", "live-td5"):
        for checks in ("green", "pending", "not_run", "red"):
            (o,) = workorders.red_prs([_lift(name=name, checks=checks)], [], T0, {}, HOUR, prio)[0]
            assert (o["id"], o["lift"], o["entry"], o["gate"]) == ("pr:1900", True, "TD-1450", f"event ({name})")
            assert o["context"] == f"https://github.com/o/r/pull/1900 · lifts TD-1450 event ({name})", name
            assert o["priority"] == "Medium" and o["pickable"] == "yes" and o["lift_since"] == T0.isoformat()
            assert "sync" not in o
    # an entry the ledger does not hold is High, as every other order
    (o,) = workorders.red_prs([_lift()], [], T0, {}, HOUR)[0]
    assert o["priority"] == "High"
    for pr in (_lift(draft=True), _lift(fork=True), _lift(branch="lift/TD-1450/decision-paul")):
        assert workorders.red_prs([pr], [], T0 + 3 * HOUR, {}, HOUR, prio)[0] == [], pr
    for name, gate in (("livefoo", "event (livefoo)"), ("until", "until"), ("until-2026-11-20", "until 2026-11-20")):
        (o,) = workorders.red_prs([_lift(name=name)], [], T0, {}, HOUR, prio)[0]
        assert (o["gate"], o["context"].split(" · ")[1]) == (gate, f"lifts TD-1450 {gate}"), name
    # not stamped by the reading: no order
    assert workorders.red_prs([_lift(lift=False)], [], T0 + 3 * HOUR, {}, HOUR)[0] == []
    # a red draft lift is a red draft: no order, as any draft
    red_draft = _lift(draft=True, checks="red", red_since=T0.isoformat())
    assert workorders.red_prs([red_draft], [], T0 + 3 * HOUR, {}, HOUR)[0] == []


@pytest.mark.unit
def test_a_held_lift_pr_is_no_order_and_its_idle_holder_is_told_then_passed_over_on_lift_since():
    working = _rec(state="working", progress=[ProgressEntry(ref="pr:1900")])
    assert workorders.red_prs([_lift()], [working], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    holder = _rec(progress=[ProgressEntry(ref="pr:1900")])
    orders, told, notes = workorders.red_prs([_lift()], [holder], T0 + HOUR, {}, HOUR)
    assert orders == [] and [(sid, p["number"]) for sid, p in notes] == [("ao-g1", 1900)]
    assert told == {"1900": {"red_since": T0.isoformat(), "at": (T0 + HOUR).isoformat()}}
    note = workorders.pr_note(notes[0][1])
    assert note.startswith("lift PR #1900 has been open since") and "lifts TD-1450 event (live)" in note
    orders, kept, notes = workorders.red_prs([_lift()], [holder], T0 + 2 * HOUR, told, HOUR)
    assert [o["id"] for o in orders] == ["pr:1900"] and orders[0]["lift"] and notes == []


def _sweep(n=1950, branch="sweep/2026-11-15", since=T0, checks="green", **kw):
    pr = {"number": n, "title": "board: gate sweep 2026-11-15 — 1 filed, 0 closed", "branch": branch}
    return {**pr, "url": f"https://github.com/o/r/pull/{n}", "author": "a", "checks": checks, "failing": [],
            "sweep": "sweep", "sweep_since": since.isoformat(), "head": "abc", **kw}  # fmt: skip


@pytest.mark.unit
def test_a_sweep_pr_is_one_medium_order_at_once_keyed_on_sweep_since_whatever_its_checks():
    """TD-1854, design §4.4 *A PR the gate sweep opens is the team's at once*: a sweep PR (`sweep/<date>`, or
    `notices/<slug>-sweep-<date>`) is one Medium `pr:` order from its first reading, red, conflicting or pending,
    its `Context` the URL and the gate sweep's board items — never a red order beside it, and never a filing
    order; a draft, a fork and a head `sweep_of` does not read are none."""
    notices = "notices/shiftlead-ledgerboard-sweep-2026-11-15"
    for pr in (_sweep(), _sweep(checks="red", red_since=T0.isoformat()), _sweep(conflicting=True, red_since="x"),
               _sweep(checks="pending"), _sweep(branch=notices, sweep="notices"),
               _sweep(filing=True, filing_head="abc", created=(T0 - 30 * HOUR).isoformat())):  # fmt: skip
        (o,) = workorders.red_prs([pr], [], T0, {}, HOUR, filing_after=HOUR)[0]
        # the mark carries its kind, `sweep_of`'s (TD-2222), so a reader picks its words by it
        assert (o["id"], o["sweep"], o["sweep_since"], o["priority"]) == (
            "pr:1950",
            pr["sweep"],
            T0.isoformat(),
            "Medium",
        )
        assert o["context"] == "https://github.com/o/r/pull/1950 · the gate sweep's board items"
        assert "lift" not in o and "filing" not in o
    for pr in (_sweep(draft=True), _sweep(fork=True), _sweep(sweep=None)):
        assert workorders.red_prs([pr], [], T0 + 3 * HOUR, {}, HOUR)[0] == [], pr
    # a head under the prefix that sweep_of does not read is the filing rule's, never this one's
    other = _sweep(branch="sweep/cleanup", sweep=None, sweep_since=None, checks="red", red_since=T0.isoformat())
    (o,) = workorders.red_prs([other], [], T0 + 3 * HOUR, {}, HOUR)[0]
    assert "sweep" not in o and "conflicting" not in o["context"]
    holder = _rec(progress=[ProgressEntry(ref="pr:1950")])
    orders, told, notes = workorders.red_prs([_sweep()], [holder], T0 + HOUR, {}, HOUR)
    assert orders == [] and workorders.pr_note(notes[0][1]).startswith("sweep PR #1950 has been open since")
    assert "the gate sweep's board items — take it or say why" in workorders.pr_note(notes[0][1])
    assert workorders.red_holders([_sweep(checks="red", red_since="x")], [holder], T0, HOUR) == {"1950": ["ao-g1"]}


@pytest.mark.unit
def test_a_forks_lift_or_sweep_pr_is_no_gate_order_and_has_no_holder():
    """TD-2632, design §4.4 *A PR the gate sweep opens is the team's at once*: a lift or sweep PR is never a
    fork's, since anyone's fork can name its branch `lift/TD-n/live`. `red_prs` skips a fork again on its own,
    so these read the predicates and `red_holders` (which the pages' *held by* reads) directly."""
    for own, fork in ((_lift(), _lift(fork=True)), (_sweep(), _sweep(fork=True))):
        assert workorders.is_gate_order(own) and not workorders.is_gate_order(fork), fork["branch"]
    assert workorders.is_lift_order(_lift()) and not workorders.is_lift_order(_lift(fork=True))
    assert workorders.is_sweep_order(_sweep()) and not workorders.is_sweep_order(_sweep(fork=True))
    holder = _rec(progress=[ProgressEntry(ref="pr:1900"), ProgressEntry(ref="pr:1950")])
    for pr in (_lift(), _sweep()):
        assert workorders.red_holders([pr], [holder], T0, HOUR) == {str(pr["number"]): ["ao-g1"]}
        assert workorders.red_holders([{**pr, "fork": True}], [holder], T0, HOUR) == {}, pr["branch"]


@pytest.mark.unit
def test_a_gate_head_that_is_no_order_now_is_never_a_red_or_filing_order():
    """TD-1854 (*One predicate decides*): an `until-<date>` lift before its day (no `lift_since`) red past
    `ORPHAN_AFTER` is no red order, and a held sweep PR with a read open is none either, nor listed held."""
    early = _lift(name="until-2026-11-20", lift_since=None, checks="red", red_since=T0.isoformat())
    assert workorders.red_prs([early], [], T0 + 30 * HOUR, {}, HOUR)[0] == []
    assert not workorders.is_gate_order(early)
    holder = _rec(progress=[ProgressEntry(ref="pr:1900")])
    assert workorders.red_holders([early], [holder], T0 + 30 * HOUR, HOUR) == {}
    held = _sweep(held=["docs/user_attention.md"], held_head="abc")
    reads = {"1950": [{"state": "open", "to": "techlead"}]}
    assert workorders.is_gate_order(held) and not workorders.is_gate_order(held, reads)
    assert workorders.read_open(held, reads) and not workorders.read_open(held, {"1950": [{"state": "closed"}]})
    assert workorders.red_prs([held], [], T0, {}, HOUR, reads=reads)[0] == []
    # a held of another head counts as empty: still an order while the read is open
    assert workorders.is_gate_order({**held, "held_head": "old"}, reads)
    assert not workorders.filing_row(_sweep(filing=True))


async def test_the_tick_gives_a_lift_order_its_entrys_priority_from_the_ledger(agent, tmp_path):
    """TD-1588, design §4.4 *A PR the gate sweep opens is the team's at once* (TD-1450): the tick's `_red_prs`
    reads each entry's priority from the repo's ledger reading, so a lift PR whose entry is Medium is a
    Medium order, and one whose entry the ledger does not hold is High."""
    from conftest import park_ticks

    await park_ticks(agent)
    root = str(tmp_path / "repo")
    entries = [{"id": "TD-1450", "priority": "medium"}, {"id": "TD-9", "priority": "low"}, "not an entry"]
    prs = [_lift(), _lift(1901, branch="lift/TD-77/live")]
    agent._repos[root] = {"name": "repo", "root": root, "prs": {"open": prs}, "ledger": {"entries": entries}}
    await agent._red_prs(T0 + HOUR)
    got = {o["id"]: o["priority"] for o in agent._repos[root]["pr_orders"]["orders"]}
    assert got == {"pr:1900": "Medium", "pr:1901": "High"}


def test_a_routed_design_answer_is_the_design_first_lanes_and_its_designers_alone():
    """TD-1705 (design §6 rule 6 *save a design's answer*): a work order the join routed (`lane:
    "design-first"`) matches a lane holding `design-first`, never one by `free-pick`, narrowed by its design's
    `owner` as an entry is; with `for`, only the lane of the record at that address, and none given no address."""
    o = {"id": "board:1a2b3c4d", "work_order": True, "pickable": "yes"}
    routed = {**o, "lane": "design-first", "design": "TD-9", "owner": "designer"}
    assert ledger_mod.lane_matches(["design-first"], routed)
    assert ledger_mod.lane_matches(["free-pick", "design-first"], routed)  # a lane holding both takes it
    assert not ledger_mod.lane_matches(["free-pick"], routed)
    assert not ledger_mod.lane_matches(["free-pick", "owner:grinder"], routed)
    assert ledger_mod.lane_matches(["design-first", "owner:designer"], routed)
    assert not ledger_mod.lane_matches(["design-first", "owner:designer"], {**routed, "owner": "techlead"})
    assert not ledger_mod.lane_matches(["design-first"], {**routed, "pickable": "no"})
    assert not ledger_mod.lane_matches(["design-first"], {**routed, "settling": True})
    mine = {**routed, "for": "designer-ao-1@node"}
    assert ledger_mod.lane_matches(["design-first"], mine, None, "designer-ao-1@node")
    assert not ledger_mod.lane_matches(["design-first"], mine, None, "designer-ao-2")
    assert not ledger_mod.lane_matches(["design-first"], mine)  # no address: no lane
    # an unrouted order is free-pick's as before, whatever address is given
    assert ledger_mod.lane_matches(["free-pick"], o, None, "grinder-ao-1")
    assert not ledger_mod.lane_matches(["design-first"], o, None, "designer-ao-1")


def test_in_lanes_gives_a_routed_order_to_its_for_record_alone_and_no_rest():
    """TD-1705: `in_lanes` reads each record's `id` as its address, so a routed order with `for` is in that
    member's `ids` alone, and an order with a `lane` is in no team's `rest`."""
    order = {
        "id": "board:1a2b3c4d",
        "work_order": True,
        "pickable": "yes",
        "for_page": "pickable",
        "lane": "design-first",
        "design": "TD-9",
        "owner": "designer",
        "for": "designer-ao-1",
    }
    records = [
        {"id": "designer-ao-1", "name": "designer-ao-1", "lane": ["design-first"], "team": "t", "state": "idle"},
        {"id": "designer-ao-2", "name": "designer-ao-2", "lane": ["design-first"], "team": "t", "state": "idle"},
        {"id": "grinder-ao-1", "name": "grinder-ao-1", "lane": ["free-pick"], "team": "t", "state": "idle"},
    ]
    got = ledger_mod.in_lanes([order], records)
    assert {m["id"]: m["ids"] for m in got["members"]} == {
        "designer-ao-1": ["board:1a2b3c4d"],
        "designer-ao-2": [],
        "grinder-ao-1": [],
    }
    assert got["rest"] == []
    # with no record at its `for` it is nobody's, and still in no rest
    assert ledger_mod.in_lanes([order], records[1:])["rest"] == []


def _answer_line(key: str = "1a2b3c4d", ctx: str = "TD-9 decision (paul)", decided: str = "One more round") -> dict:
    text = "End of rounds on TD-9: go, one more round, or hold?"  # the item's words; its Context a field (v3.0)
    return workorders.entry(
        {
            "id": f"board:{key}",
            "title": "End of rounds",
            "text": text,
            "context": ctx,
            "decided": {"text": decided, "date": "2026-11-11"},
        }
    )


def _designer(id: str, lane: list[str] | None = None, words: dict | None = None, released: dict | None = None) -> dict:
    return {
        "id": id,
        "lane": lane or ["design-first", "owner:designer"],
        "released": released or {},
        "words": words or {},
    }


def test_the_join_routes_a_designs_answer_to_its_own_designer():
    """TD-1705 (design §6 rule 6 *save a design's answer*, TD-1590's ledgerboard case): a decided line whose one
    Context gate is an open design-first entry's `decision (paul)` goes to the design-first lanes, `for` the
    designer whose newest word on the design is `claimed` or `done`; with no designer to reach it stays free-pick's."""
    led = [{"id": "TD-9", "kind": "design-first", "owner": "designer"}, {"id": "TD-10", "kind": "build", "owner": ""}]
    line = _answer_line()
    designers = [
        _designer("designer-ao-1", words={"TD-9": ("done", "2026-11-10T10:00:00Z")}),
        _designer("designer-ao-2", words={"TD-9": ("claimed", "2026-11-09T10:00:00Z")}),
        _designer(
            "grinder-ao-1", lane=["free-pick", "owner:grinder"], words={"TD-9": ("claimed", "2026-11-11T09:00:00Z")}
        ),
    ]
    [got] = workorders.join([line], led, designers)
    assert {k: got.get(k) for k in workorders.ROUTED} == {
        "lane": "design-first",
        "design": "TD-9",
        "owner": "designer",
        "for": "designer-ao-1",
    }, "the newest claimed-or-done designer; a grinder's word on the design is no designer's"
    assert ledger_mod.lane_matches(["design-first"], got, None, "designer-ao-1")
    assert not ledger_mod.lane_matches(["free-pick"], got, None, "grinder-ao-1")
    # its newest word a drop: the other designer is its `for`; no word at all: every designer, no `for`
    designers[0]["words"]["TD-9"] = ("dropped", "2026-11-11T10:00:00Z")
    assert workorders.join([line], led, designers)[0]["for"] == "designer-ao-2"
    assert "for" not in workorders.join([line], led, [_designer("designer-ao-1")])[0]
    # no designer to reach (none, or only a grinder): free-pick's as before, `entry()`'s empty owner
    for none in ([], designers[2:]):
        [free] = workorders.join([line], led, none)
        assert free is line and not any(k in free for k in ("lane", "design", "for")) and free["owner"] == ""
    # routed then unrouted: the fields go and the owner is empty again
    [back] = workorders.join([got], led, [])
    assert {k: back[k] for k in workorders.ROUTED if k in back} == {"owner": ""}
    # unchanged: the very same object, so a compare sees nothing moved
    assert workorders.join([got], led, designers[:1])[0] is not got
    again = workorders.join([got], led, [_designer("designer-ao-1", words={"TD-9": ("done", "2026-11-10")})])
    assert again[0] is got


def test_the_join_leaves_a_line_that_is_no_designs_answer_free_picks():
    """TD-1705: a line whose Context names a build's gate, two gates, another repo's entry, an event gate or a
    design the ledger does not hold open stays free-pick's; so does one whose design's owner no designer's lane
    takes (`techlead`, with only `[design-first, owner:designer]` lanes)."""
    led = [{"id": "TD-9", "kind": "design-first", "owner": "designer"}, {"id": "TD-10", "kind": "build", "owner": ""}]
    designers = [_designer("designer-ao-1", words={"TD-9": ("done", "2026-11-10T10:00:00Z")})]
    for ctx in (
        "TD-10 decision (paul)",
        "TD-9 decision (paul), TD-9 decision (bob)",
        "other#TD-9 decision (paul)",
        "TD-9 event (live)",
        "TD-11 decision (paul)",
    ):
        [got] = workorders.join([_answer_line(ctx=ctx)], led, designers)
        assert "lane" not in got, ctx
    techs = [{**led[0], "owner": "techlead"}]
    assert "lane" not in workorders.join([_answer_line()], techs, designers)[0]
    # a lane holding both free-pick and design-first takes it
    both = [_designer("d", lane=["free-pick", "design-first"])]
    assert workorders.join([_answer_line()], led, both)[0]["lane"] == "design-first"


def test_a_designer_that_released_the_line_at_its_answer_is_not_to_reach_until_it_is_answered_again():
    """TD-1705 with TD-1706: a designer whose `released` mark for the line was written at its present answer is
    not to reach — another designer takes it, else free-pick does — and a new answer reaches it again."""
    led = [{"id": "TD-9", "kind": "design-first", "owner": "designer"}]
    line = _answer_line()
    at = {"text": "One more round", "date": "2026-11-11"}
    mark = {line["id"]: {"at_drop": at, "told": at}}
    one = _designer("designer-ao-1", words={"TD-9": ("done", "2026-11-10")}, released=mark)
    two = _designer("designer-ao-2")
    assert workorders.join([line], led, [one, two])[0].get("for") is None
    assert workorders.join([line], led, [one, two])[0]["lane"] == "design-first", "the other designer's"
    assert "lane" not in workorders.join([line], led, [one])[0], "the repo's only designer dropped it: free-pick's"
    hold = {**line, "decided": {"text": "Hold", "date": "2026-11-12"}}
    assert workorders.join([hold], led, [one])[0]["for"] == "designer-ao-1", "answered again: to reach once more"


def _handed(n=77, since=T0, checks="green", **kw):
    pr = {"number": n, "title": "a fix", "url": f"https://github.com/o/r/pull/{n}", "branch": f"fix{n}", "head": "h"}
    row = {**pr, "author": "mallory", "checks": checks, "failing": [], "handed": True}
    return {**row, "handed_since": since.isoformat(), **kw}


@pytest.mark.unit
def test_a_handed_pr_is_one_high_order_at_once_whatever_its_checks():
    """TD-3162, design §4.4 *What a hand-over gives*: no `ORPHAN_AFTER`, green or red, one order and never a red or a
    filing one beside it; the same PR not handed, green, is still no order."""
    red = {"checks": "red", "red_since": T0.isoformat()}
    created = (T0 - timedelta(days=9)).isoformat()
    filing = {"filing": True, "filing_head": "h", "created": created}
    cases = {
        "green": (_handed(1), "review and merge it"),
        "red": (_handed(2, failing=["test (3.13)"], **red), "test (3.13)"),
        "red, unnamed": (_handed(3, **red), "a check failed"),
        "conflicting": (_handed(4, conflicting=True, red_since=T0.isoformat()), "conflicting"),
        "conflicting, pending": (_handed(5, checks="pending", conflicting=True), "conflicting"),
        "conflicting, CI never ran": (_handed(6, checks="not_run", conflicting=True), "conflicting"),
        "filing": (_handed(7, **filing), "review and merge it"),
        "no checks": (_handed(8, checks="none"), "review and merge it"),
    }
    for word, (pr, why) in cases.items():
        for at in (T0, T0 + 3 * HOUR):
            (o,) = workorders.red_prs([pr], [], at, {}, HOUR, filing_after=HOUR)[0]
            assert (o["id"], o["handed"], o["handed_since"], o["reason"], o["priority"], o["pickable"]) == (
                f"pr:{pr['number']}", True, T0.isoformat(), why, "High", "yes"), word  # fmt: skip
            assert o["context"] == f"{pr['url']} · handed over: {why}" and "filing" not in o, word
    for checks in ("green", "none"):
        own = {k: v for k, v in _handed(checks=checks).items() if k not in ("handed", "handed_since")}
        assert workorders.red_prs([own], [], T0 + 9 * HOUR, {}, HOUR, filing_after=HOUR)[0] == []


@pytest.mark.unit
def test_a_handed_pr_waits_as_a_draft_or_while_its_checks_do_and_is_then_no_other_order():
    old = {"filing": True, "filing_head": "h", "created": (T0 - timedelta(days=9)).isoformat()}
    waits = [
        _handed(1, draft=True),
        _handed(2, draft=True, checks="red", red_since=T0.isoformat()),
        _handed(3, checks="pending", **old),
        _handed(4, checks="not_run", **old),
    ]
    assert workorders.red_prs(waits, [], T0 + 9 * HOUR, {}, HOUR, filing_after=HOUR) == ([], {}, [])
    assert not any(workorders.is_filing_order(p, T0 + 9 * HOUR, HOUR, [], {}) for p in waits)


@pytest.mark.unit
def test_a_handed_sync_or_gate_sweep_pr_keeps_its_own_kind():
    over = {"handed": True, "handed_since": T0.isoformat()}
    lift = {"branch": "lift/TD-7/live", "lift": True, "lift_since": T0.isoformat()}
    sweep = {"branch": "sweep/2026-11-15", "sweep": "sweep", "sweep_since": T0.isoformat()}
    prs = [_sync(1, **over), _sync(2, draft=True, **over), _handed(3, **lift), _handed(4, **sweep)]
    orders = workorders.red_prs(prs, [], T0, {}, HOUR)[0]
    assert [[k for k in ("sync", "lift", "sweep", "handed") if o.get(k)] for o in orders] == [
        ["sync"], ["sync"], ["lift"], ["sweep"]]  # fmt: skip
    # one the sync rule or the sweep's rule holds back now waits on that rule, never a `handed` order meanwhile
    early = _handed(5, branch="lift/TD-7/until-2099-01-01", lift=True)
    held_back = [_sync(6, sync_home=True, **over), early]
    assert workorders.red_prs(held_back, [], T0 + 9 * HOUR, {}, HOUR)[0] == []


@pytest.mark.unit
def test_a_held_handed_pr_is_no_order_and_its_idle_holder_is_told_then_passed_over_on_handed_since():
    pr = _handed(red_since=(T0 - 5 * HOUR).isoformat(), checks="red", failing=["test"])
    working = _rec(state="working", git={"branch": "fix77"})
    assert workorders.red_prs([pr], [working], T0 + 3 * HOUR, {}, HOUR) == ([], {}, [])
    assert workorders.red_holders([pr], [working], T0, HOUR) == {"77": ["ao-g1"]}
    assert workorders.red_holders([{**pr, "draft": True}], [working], T0, HOUR) == {}
    holder = _rec(progress=[ProgressEntry(ref="pr:77")])
    assert workorders.red_prs([pr], [holder], T0 + HOUR - timedelta(seconds=1), {}, HOUR) == ([], {}, [])
    orders, told, notes = workorders.red_prs([pr], [holder], T0 + HOUR, {}, HOUR)
    assert orders == [] and told == {"77": {"red_since": T0.isoformat(), "at": (T0 + HOUR).isoformat()}}
    note = workorders.pr_note(notes[0][1])
    assert note == f"PR #77 was handed to the sessions at {T0.isoformat()}: test — take it or say why"
    # its checks run again meanwhile: no order, and the memory of who was told is kept
    assert workorders.red_prs([_handed(checks="pending")], [holder], T0 + 3 * HOUR, told, HOUR) == ([], told, [])
    orders, kept, notes = workorders.red_prs([pr], [holder], T0 + 2 * HOUR, told, HOUR)
    assert [o["id"] for o in orders] == ["pr:77"] and orders[0]["handed"] and kept == told and notes == []
