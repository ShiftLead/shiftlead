"""The home measures the code's size before an audit that asks for it (design §4.9c, TD-3675)."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import test_stage_audit_pass as ap
import test_stage_audit_start as starts
from test_stage_audit_pass import NOW, World, facts, flow, git, one, session
from test_stage_audit_start import wise

from shiftlead import code_size, flow3, stage_audit, stage_audit_pass, stage_audit_start
from shiftlead.stagerecord import StageStore

pytestmark = pytest.mark.unit
root, store, world = ap.root, ap.store, starts.world

CFG = code_size.Config(("src/**", "test/**", "!src/vendor/**"), ("test/**", "**/test_*"))
SIZE = {"source": ["src/**"], "tests": ["test/**"]}


class Repo:
    def __init__(self, at: Path) -> None:
        self.at = at
        subprocess.run(["git", "init", "-q", "-b", "main", str(at)], check=True)
        git(at, "config", "user.email", "t@example.com")
        git(at, "config", "user.name", "t")

    def write(self, path: str, lines: int, word: str = "x") -> None:
        f = self.at / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("".join(f"{path} {word} {i}\n" for i in range(lines)))

    def commit(self, days_ago: int, message: str = "c") -> str:
        when = f"@{int(NOW.timestamp()) - days_ago * 86400} +0000"
        git(self.at, "add", "-A")
        env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", str(self.at), "commit", "-q", "--allow-empty", "-m", message], check=True, env=env)
        return git(self.at, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path / "code")


@pytest.fixture
def grown(repo: Repo) -> dict:
    """A month of a small repo: its state 40 days ago, then growth, a moved file, a new one and a binary one."""
    repo.write("src/a.py", 10)
    repo.write("src/moved.py", 30)
    repo.write("test/test_a.py", 5)
    repo.write("src/vendor/big.py", 100)
    repo.write("docs/x.md", 7)
    old = repo.commit(40)
    repo.write("src/a.py", 14)
    repo.commit(20)
    git(repo.at, "mv", "src/moved.py", "src/kept.py")
    repo.commit(10)
    repo.write("src/new.py", 8)
    repo.write("src/test_near.py", 3)  # both lists match it: a test
    (repo.at / "src" / "blob.py").write_bytes(b"\0\1\2\n" * 50)
    repo.write("src/notes.txt", 9)  # no source extension
    read_from = repo.commit(5)
    repo.write("src/a.py", 16)
    base = repo.commit(1)
    return {"old": old, "read_from": read_from, "base": base}


def test_the_lines_at_both_ends_and_what_was_added_and_removed(repo, grown):
    got = code_size.read(repo.at, grown["base"], grown["read_from"], CFG)
    assert got["since"] == grown["old"]
    # source: a 10+30 then; a 16, kept 30, new 8 now. The move is no growth; the binary and the .txt never count.
    assert got["source"] == {"then": 40, "now": 54, "added": 14, "removed": 0}
    assert got["tests"] == {"then": 5, "now": 8, "added": 3, "removed": 0}
    assert got["run"] == {"source": {"added": 2, "removed": 0}, "tests": {"added": 0, "removed": 0}}


def test_the_three_lists(repo, grown):
    got = code_size.read(repo.at, grown["base"], None, CFG)
    assert got["grew"] == [
        {"path": "src/new.py", "by": 8, "lines": 8, "new": True},
        {"path": "src/a.py", "by": 6, "lines": 16, "new": False},
    ]
    largest = [(r["path"], r["lines"]) for r in got["largest"]]
    assert largest == [("src/kept.py", 30), ("src/a.py", 16), ("src/new.py", 8)]
    assert got["touched"] == [
        {"path": "src/a.py", "merges": 2, "lines": 16},
        {"path": "src/kept.py", "merges": 1, "lines": 30},
        {"path": "src/new.py", "merges": 1, "lines": 8},
    ]
    assert got["run"] is None


def test_a_move_keeps_its_merges_and_across_kinds_is_counted_whole(repo):
    repo.write("src/a.py", 10)
    repo.commit(40)
    repo.write("src/a.py", 11)
    repo.commit(9)
    git(repo.at, "mv", "src/a.py", "src/b.py")
    mid = repo.commit(8)
    got = code_size.read(repo.at, mid, None, CFG)
    assert got["touched"] == [{"path": "src/b.py", "merges": 2, "lines": 11}]
    (repo.at / "test").mkdir()
    git(repo.at, "mv", "src/b.py", "test/b.py")
    got = code_size.read(repo.at, repo.commit(1), mid, CFG)
    assert got["run"] == {"source": {"added": 0, "removed": 11}, "tests": {"added": 11, "removed": 0}}


def test_a_repo_younger_than_thirty_days_counts_from_the_empty_tree(repo):
    repo.write("src/a.py", 4)
    base = repo.commit(3)
    got = code_size.read(repo.at, base, base, CFG)
    assert got["since"] is None
    assert got["source"] == {"then": 0, "now": 4, "added": 4, "removed": 0}
    assert got["grew"] == [{"path": "src/a.py", "by": 4, "lines": 4, "new": True}]
    assert got["run"] == {"source": {"added": 0, "removed": 0}, "tests": {"added": 0, "removed": 0}}
    text = stage_audit_start.told(
        {"name": "c", "every": "1 days", "size": SIZE},
        team="t",
        base=base,
        read_from=base,
        size={**got, "day": "2026-11-25"},
    )
    assert "the repo being younger than 30 days" in text and "4 lines, 0 at the start" in text


def test_a_read_that_cannot_run_says_why(repo):
    base = repo.commit(1)
    with pytest.raises(code_size.Unread, match="bound of 0 s"):
        code_size.read(repo.at, base, None, CFG, bound=0)
    with pytest.raises(code_size.Unread, match="`git log` failed"):
        code_size.read(repo.at, "0" * 40, None, CFG)


def test_the_reader_keeps_a_reading_of_the_same_commits(repo, grown, monkeypatch):
    size = code_size.reader(repo.at)
    first = size(grown["base"], None, CFG)
    monkeypatch.setattr(code_size, "read", lambda *_a, **_k: pytest.fail("read again"))
    assert size(grown["base"], None, CFG) == first


# --- the check and what a repo may set


def audit_doc(**keys) -> dict:
    doc = wise()
    doc["audits"][0].update(keys)
    return doc


def problems(doc: dict) -> list[str]:
    return flow3.check(doc, place="package", flow_dir=flow3.PACKAGE_DIR / "design-wise").problems


@pytest.mark.parametrize(
    "keys",
    [
        {},
        {"every": "never"},
        {"every": "2 days", "touching": None},
        {"batch": {"by": "cause", "max": 5}},
        {"fixes": {"paths": ["docs/**"], "to": "review"}},
        {"coverage": {"tools": [{"name": "py", "paths": ["**/*.py"], "run": "r", "format": "lcov"}]}},
        {"prompts": "ask", "also": "more"},
    ],
)
def test_size_is_accepted_beside_each_other_key(keys):
    doc = audit_doc(size=SIZE, **keys)
    doc["audits"][0] = {k: v for k, v in doc["audits"][0].items() if v is not None}
    assert [p for p in problems(doc) if "size" in p] == []
    with_size = problems(doc)
    del doc["audits"][0]["size"]
    assert with_size == problems(doc)


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ({"tests": ["test/**"]}, "needs `source`"),
        ({"source": []}, "`source` is a list of globs"),
        ({"source": ["src/**"], "tests": "test/**"}, "`tests` is a list of globs"),
        ({"source": ["src/**"], "vendor": []}, "has no key `vendor`"),
        (["src/**"], "is `{source:"),
    ],
)
def test_size_is_refused(raw, why):
    assert any("`size:`" in p and why in p for p in problems(audit_doc(size=raw)))


def test_a_repo_sets_size_and_null_takes_it_off():
    text = (flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8")
    lay = lambda keys: flow3.lay(  # noqa: E731
        "design-wise", text, flow3.RepoFlows({"design-wise": {"audits": {"docs-audit": keys}}}, written=True)
    )
    got = lay({"size": SIZE})
    assert not got.problems and got.sets == {"docs-audit": ["size"]} and got.doc["audits"][0]["size"] == SIZE
    assert any("sets no `size:` to take off" in p for p in lay({"size": None}).problems)


# --- the pass: what is read, kept and told


FIGURES = {
    "since": "a" * 40,
    "source": {"then": 1, "now": 189155, "added": 61968, "removed": 6590},
    "tests": {"then": 2, "now": 3, "added": 1, "removed": 0},
    "run": {"source": {"added": 7, "removed": 1}, "tests": {"added": 0, "removed": 0}},
    "grew": [{"path": "src/new.py", "by": 8, "lines": 8, "new": True}],
    "largest": [{"path": "src/big.py", "lines": 9000}],
    "touched": [{"path": "src/hot.py", "merges": 116, "lines": 500}],
}


class Sized(World):
    """A `World` whose size read answers, or raises, what the test sets, keeping what each session was told."""

    def __init__(self, *, fails: str | None = None, **kw) -> None:
        super().__init__(**kw)
        self.fails, self.reads, self.told = fails, [], []

    def reach(self):
        plain = super().reach()

        def start(team, key, base, came, freed=False, **kw):
            self.told.append(kw.get("size"))
            return plain.start(team, key, base, came, freed=freed)

        def size(base, read_from, cfg):
            self.reads.append((base, read_from, cfg.source))
            if self.fails:
                raise code_size.Unread(self.fails)
            return dict(FIGURES)

        return replace(plain, start=start, size=size, day_before=lambda _b: "d" * 40)


def sized_facts(**kw) -> stage_audit_pass.AuditFacts:
    doc = flow("1 days")
    doc["audits"][0]["size"] = SIZE
    return facts("1 days", docs={"t": doc}, **kw)


def offer_again(store: StageStore, w: World):
    """The pass finds the run's holder lost and offers it again."""
    held = store.audit("t", "docs")["holder"]
    return one(store, sized_facts(sessions={held: session(held, state="exited")}), w)


def test_a_start_reads_at_its_base_keeps_the_figures_and_tells_them(store):
    w = Sized()
    one(store, sized_facts(), w)
    assert w.reads == [("c0ffee", "d" * 40, ("src/**",))]
    size = store.audit("t", "docs")["size"]
    assert size == {**FIGURES, "base": "c0ffee", "read_from": "d" * 40, "day": "2026-11-25"}
    assert w.told == [size]


def test_a_run_offered_again_is_told_the_records_figures_where_they_are_its_own(store):
    w = Sized()
    one(store, sized_facts(), w)
    offer_again(store, w)
    assert len(w.reads) == 1 and w.told[1] == w.told[0]


def failed_first_read(store: StageStore) -> tuple[Sized, stage_audit_pass.AuditFacts, dict]:
    """A run that read, ended, and a next run whose first read failed: the pass's facts then, and the figures kept."""
    w = Sized()
    one(store, sized_facts(), w)
    last = store.audit("t", "docs")["size"]
    with store.locked():  # the run ended, so the next clock starts another
        store.put_audit("t", "docs", stage_audit.finished(store.audit("t", "docs"), "nothing-found", "r", NOW))
    later = replace(sized_facts(), now=NOW.replace(day=28))
    w.fails, w.head = "the read passed its bound of 60 s", "feed"
    assert one(store, later, w).made.made
    return w, later, last


def lose(store: StageStore, f: stage_audit_pass.AuditFacts, w: World) -> None:
    held = store.audit("t", "docs")["holder"]
    one(store, replace(f, sessions={held: session(held, state="exited")}), w)


def test_a_failed_read_starts_the_session_with_the_reason_and_keeps_the_last_figures(store):
    w, later, last = failed_first_read(store)
    assert w.told[-1] == {"unread": "the read passed its bound of 60 s"}
    assert store.audit("t", "docs")["size"] == last
    # offered again, the run never takes the earlier run's figures: it reads again, and is told only that it failed
    lose(store, later, w)
    assert w.reads[-1][0] == "feed" and w.told[-1] == {"unread": "the read passed its bound of 60 s"}
    assert store.audit("t", "docs")["size"] == last


def test_a_run_whose_first_read_failed_reads_again_when_offered_again(store):
    w, later, _ = failed_first_read(store)
    w.fails = None
    lose(store, later, w)
    assert w.reads[-1][0] == "feed" and w.told[-1]["base"] == "feed"
    assert store.audit("t", "docs")["size"] == w.told[-1]


def test_an_audit_with_no_size_reads_and_records_nothing(store):
    w = Sized()
    one(store, facts("1 days"), w)
    assert w.reads == [] and w.told == [None] and "size" not in store.audit("t", "docs")


def test_a_measured_runs_queued_record_carries_the_last_figures():
    prior = {"size": {"base": "a"}}
    assert stage_audit.queued("b", NOW, "h", prior=prior)["size"] == {"base": "a"}


# --- what the session is told


def test_the_session_is_told_the_figures_and_what_to_do_with_them():
    text = stage_audit_start.told(
        {"name": "c", "every": "1 days", "size": SIZE}, team="t", base="b" * 40, size={**FIGURES, "day": "2026-12-23"}
    )
    for said in (
        "Source: 189,155 lines, 1 at the start; 61,968 added and 6,590 removed between",
        "in your own range 7 added and 1 removed",
        "`src/new.py` +8, now 8 lines, new",
        "`src/big.py` 9,000 lines",
        "`src/hot.py` 116 merges, 500 lines",
        "At most two entries a run",
        "Nothing twice",
        "fact-check",
    ):
        assert said in text
    plain = stage_audit_start.told({"name": "c", "every": "1 days"}, team="t", base="b" * 40)
    assert "size" not in plain
    failed = stage_audit_start.told(
        {"name": "c", "every": "1 days", "size": SIZE}, team="t", base="b" * 40, size={"unread": "too slow"}
    )
    assert "The size figures could not be read: too slow" in failed and "Source:" not in failed


def test_a_team_on_a_node_is_told_the_figures_in_its_prompt(world):
    org, team, _ = world
    got = stage_audit_start.launch(
        org, team, audit_doc(size=SIZE), "Docs audit", host="h", here="h", size={**FIGURES, "day": "2026-12-23"}
    )
    assert "Source: 189,155 lines" in got.launch.prompt
    org.checkout = lambda _repo, _host: str(world[2])
    remote = stage_audit_start.launch(
        org,
        team,
        audit_doc(size=SIZE),
        "Docs audit",
        host="node",
        here="h",
        size={**FIGURES, "day": "2026-12-23"},
        files=SimpleFiles(world[2]),
    )
    assert remote.launch.host == "node" and "Source: 189,155 lines" in remote.launch.prompt


class SimpleFiles:
    """A node's checkout read as the home reads it: from a directory."""

    def __init__(self, at: Path) -> None:
        self.at = at

    def is_dir(self, path) -> bool:
        return True

    def read(self, path) -> str | None:
        f = Path(path)
        return f.read_text(encoding="utf-8") if f.is_file() else None


# --- the count of open entries the session is told to run


def ledger_repo(tmp_path: Path) -> Path:
    """A repo `ledger.py new` files in: this checkout's agent-cadence pin, and an origin for the id counter."""
    at = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / "o.git")], check=True)
    Repo(at)
    git(at, "remote", "add", "origin", str(tmp_path / "o.git"))
    (at / "docs" / "ledger" / "archive").mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[1] / "docs" / "cadence.toml", at / "docs")
    git(at, "add", "-A")
    git(at, "commit", "-q", "-m", "init")
    git(at, "push", "-q", "origin", "main")
    return at


def ledger_new(at: Path, n: int, why: str) -> None:
    (at.parent / "why.md").write_text(why + "\n")
    (at.parent / "text.md").write_text("Something.\n")
    subprocess.run(
        ["agent-cadence", "run", "ledger.py", "new", "--ledger", str(at / "docs" / "ledger")]
        + ["--title", f"Entry number {n} is wanted", "--priority", "Low", "--type", "debt"]
        + ["--why", "../why.md", "--fix", "../text.md", "--done-when", "../text.md"],
        check=True,
        cwd=at,
        capture_output=True,
    )


@pytest.mark.skipif(shutil.which("agent-cadence") is None, reason="no agent-cadence")
def test_the_told_count_finds_open_size_entries_alone(tmp_path):
    at = ledger_repo(tmp_path)
    ledger = at / "docs" / "ledger"
    ledger_new(at, 1, "From the size figures: src/a.py is 900 lines.")
    ledger_new(at, 2, "A bug. It says From the size figures: in passing.")
    ledger_new(at, 3, "From the size figures: an old one.")
    (ledger / "TD-003.md").rename(ledger / "archive" / "TD-003.md")
    text = stage_audit_start.told({"name": "c", "every": "1 days", "size": SIZE}, team="t", base="b" * 40)
    command = text.split("file only up to two: `")[1].split("`")[0]
    out = subprocess.run(command, shell=True, cwd=at, capture_output=True, text=True, check=True).stdout
    assert out.split() == ["docs/ledger/TD-001.md"]
