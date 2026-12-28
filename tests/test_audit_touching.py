"""An audit counts only the merges that touch its paths, and its run record keeps where it reads from (design §4.9c
*An audit counts the merges that touch its paths*, *The run reads from `read_from` to its base*, *A handed-on pull
request closed unmerged gives its range back*; TD-3037)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
import test_stage_audit_pass as ap
import yaml

from shiftlead import audit_globs, flow3, flow_save, stage_audit, stage_audit_pass, stage_audit_start
from shiftlead.stage_audit_end import end_audit
from shiftlead.stagerecord import StageStore
from shiftlead.ui import app as app_mod

pytestmark = pytest.mark.unit

RECORDS = ["!docs/ledger/**", "!docs/user_attention/**", "!docs/user_attention.md", "!docs/claude-memory/**"]
BUILTIN = [*RECORDS, "!docs/reviews/**"]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(root: Path, *files: str) -> str:
    for f in files:
        p = root / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(p.read_text() + "x\n" if p.exists() else "x\n")
        git(root, "add", f)
    git(root, "commit", "-q", "-m", f"change {' '.join(files)}")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root


@pytest.fixture
def store(tmp_path: Path) -> StageStore:
    origin, root = tmp_path / "o.git", tmp_path / "s"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        git(root, "config", k, v)
    git(root, "remote", "add", "origin", str(origin))
    git(root, "commit", "-q", "--allow-empty", "-m", "init")
    git(root, "push", "-q", "origin", "main")
    s = StageStore(root)
    s.ensure_branch()
    return s


# -- the built-in flow and the check ----------------------------------------------------------------------------------


def test_the_builtin_flow_file_parses_and_its_touching_reads_as_strings():
    doc = yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text())
    for a in (a for a in doc["audits"] if "list" not in a):  # a `list:` audit is on a clock of days, with no globs
        assert a["every"].endswith(" merged-pull-requests") and a["touching"] == BUILTIN
        assert all(isinstance(g, str) for g in a["touching"])
    assert not flow3.check_file(flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).problems


def _audit_problems(**audit) -> list[str]:
    doc = {
        "format": 3,
        "name": "mine",
        "stages": [{"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "merge"}],
        "audits": [{"name": "Docs", "model": "sonnet", "brief": "docs", **audit}],
    }
    return [p for p in flow3.check_text(yaml.safe_dump(doc)).problems if "touching" in p]


@pytest.mark.parametrize(
    "every, touching, refused",
    [
        ("20 merged-pull-requests", ["src/**", "!docs/ledger/**"], False),
        ("6 hours", ["src/**"], True),
        ("2 days", ["src/**"], True),
        ("20 merged-pull-requests", "src/**", True),
        ("20 merged-pull-requests", [], True),
        ("20 merged-pull-requests", ["src/**", ""], True),
        ("20 merged-pull-requests", ["src/**", 3], True),
        ("20 merged-pull-requests", ["!"], True),
    ],
)
def test_rule_10_takes_touching_only_as_globs_beside_a_count_of_merges(every, touching, refused):
    got = _audit_problems(every=every, touching=touching)
    assert bool(got) == refused, got
    assert all("(rule 10)" in p for p in got)


def test_a_saved_flow_writes_a_glob_led_by_bang_or_star_quoted():
    doc = {"format": 3, "name": "x", "audits": [{"name": "A", "touching": ["!docs/ledger/**", "**/*.py", "src/**"]}]}
    text = flow_save.render(doc)
    assert "'!docs/ledger/**'" in text and "'**/*.py'" in text
    assert yaml.safe_load(text)["audits"][0]["touching"] == ["!docs/ledger/**", "**/*.py", "src/**"]


# -- one glob reader, as git reads it ---------------------------------------------------------------------------------

PATHS = ["x.py", "src/a.py", "src/deep/b.py", "docs/x.md", "docs/ledger/TD-1.md", "docs/user_attention.md", "README"]


@pytest.mark.parametrize(
    "globs",
    [["**/*.py"], ["*.py"], ["docs/**"], ["src"], BUILTIN, ["docs/**", "!docs/ledger/**"], ["src/*.py"], ["?EADME"]],
)
def test_the_glob_reader_takes_the_paths_git_takes(repo, globs):
    for p in PATHS:
        commit(repo, p)
    by_git = set(git(repo, "ls-files", "--", *audit_globs.pathspecs(globs)).split())
    assert {p for p in PATHS if audit_globs.matches(p, globs)} == by_git


def test_a_merge_touching_only_the_records_does_not_count_under_the_builtin_and_py_counts_a_top_level_file(repo):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, "docs/ledger/TD-1.md")
    commit(repo, "docs/ledger/TD-2.md", "docs/user_attention/a.md")
    commit(repo, "x.py")
    commit(repo, "src/a.py", "docs/ledger/TD-3.md")
    count = stage_audit_pass.merged_since(repo, "HEAD")
    assert count(base) == 4  # no `touching:`: every first-parent commit
    assert count(base, BUILTIN) == 2
    assert count(base, ["**/*.py"]) == 2, "`**/*.py` takes the top-level x.py"
    assert count(base, ["docs/**"]) == 3


# -- read_from on the run record --------------------------------------------------------------------------------------


def test_read_from_moves_to_the_base_at_a_read_end_and_carries_through_other_and_lost():
    run = stage_audit.started("s-1", "b2", ap.NOW, read_from="b1")
    assert run["read_from"] == "b1"
    for outcome in ("findings-filed", "nothing-found"):
        assert stage_audit.finished(run, outcome, "r", ap.NOW)["read_from"] == "b2"
    assert stage_audit.finished(run, "other", "r", ap.NOW)["read_from"] == "b1"
    rested = stage_audit.rested(run, stage_audit.AuditAct("rest", "lost"), "b9", ap.NOW)
    assert (rested["base"], rested["read_from"]) == ("b9", "b1")
    nxt = stage_audit.started("s-2", "b3", ap.NOW, read_from=stage_audit.read_from_of(rested), prior=rested)
    assert nxt["read_from"] == "b1"


class _One:
    """A store of one run record, as `test_stage_audit_end` fakes it."""

    def __init__(self, record):
        self.record = record

    def locked(self):
        from contextlib import nullcontext

        return nullcontext()

    def audit(self, team, key):
        return self.record

    def put_audit(self, team, key, record, **_kw):
        self.record = record


def test_an_other_end_through_ao_stage_end_carries_read_from():
    run = {**stage_audit.started("s-1", "b2", ap.NOW, read_from="b1"), "holder": "s-1"}
    s = _One(run)
    end_audit(s, "audit:core/docs", "s-1", "other", "why", team="core", given=list)
    assert s.record["read_from"] == "b1" and s.record["ended"]["outcome"] == "other"
    s = _One(dict(run))
    end_audit(s, "audit:core/docs", "s-1", "nothing-found", "looked", team="core", given=list)
    assert s.record["read_from"] == "b2"


def test_a_record_kept_before_read_from_takes_the_newest_read_runs_base_from_its_history(store):
    w = ap.World(head="h5")
    older = stage_audit.finished(stage_audit.started("s-1", "b1", ap.NOW), "nothing-found", "r", ap.NOW)
    newer = stage_audit.finished(stage_audit.started("s-2", "b2", ap.NOW), "findings-filed", "TD-1", ap.NOW)
    for r in (older, newer):
        r.pop("read_from")  # as a record written before TD-3037 has it
        store.put_audit("t", "docs", r)
    started = stage_audit.started("s-3", "b3", ap.NOW - timedelta(days=2))
    store.put_audit("t", "docs", started)
    store.put_audit("t", "docs", stage_audit.finished(started, "other", "why", ap.NOW))
    w.merged = 10
    got = ap.one(store, ap.facts(), w)
    assert got.act.name == "start" and got.made.made
    assert store.audit("t", "docs")["read_from"] == "b2", "the base of the newest run that read its range"


def test_a_first_run_reads_from_a_day_before_its_base_and_is_told_both(store):
    w = ap.World(head="h1")
    seen = []
    base = w.reach()
    reach = stage_audit_pass.AuditReach(
        lambda *a, **k: seen.append(k) or base.start(*a),
        base.claim,
        base.end,
        base.head,
        base.merged_since,
        day_before=lambda b: f"day-before-{b}",
    )
    (got,) = stage_audit_pass.audit_pass(store, ap.facts(), reach)
    assert got.made.made and seen[0]["read_from"] == "day-before-h1"
    assert store.audit("t", "docs")["read_from"] == "day-before-h1"


def test_day_before_is_the_first_parent_commit_a_day_before_the_base(tmp_path):
    root = tmp_path / "d"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    days = ("2026-11-20T10:00:00Z", "2026-11-23T10:00:00Z", "2026-11-24T09:00:00Z", "2026-11-25T10:00:00Z")
    for day in days:
        env = {**os.environ, "GIT_COMMITTER_DATE": day, "GIT_AUTHOR_DATE": day}
        env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
        env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        subprocess.run(["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", day], check=True, env=env)
    first, a, b, c = (git(root, "rev-parse", f"HEAD~{n}") for n in (3, 2, 1, 0))
    before = stage_audit_pass.day_before(root)
    assert before(c) == b and before(b) == first
    assert before(first) == first, "a branch younger than a day reads from its first commit"


def test_the_runs_brief_says_both_commits_and_its_pathspecs():
    audit = {"name": "Docs audit", "every": "20 merged-pull-requests", "touching": ["src/**", "!docs/ledger/**"]}
    told = stage_audit_start.told(audit, team="core", base="b" * 40, read_from="a" * 40)
    assert "a" * 40 in told and "b" * 40 in told
    specs = "':(glob)src/**' ':(exclude,glob)docs/ledger/**'"
    assert f"git log --first-parent --oneline {'a' * 40}..{'b' * 40} -- {specs}" in told
    plain = stage_audit_start.told({**audit, "touching": None}, team="core", base="b" * 40, read_from="a" * 40)
    assert f"{'a' * 40}..{'b' * 40}`" in plain


# -- handed pull requests give their range back -----------------------------------------------------------------------


def _ended(read_from: str, handed: list, **over) -> dict:
    run = stage_audit.finished(stage_audit.started("s-1", "b5", ap.NOW, read_from="b1"), "findings-filed", "", ap.NOW)
    return {**run, "read_from": read_from, "handed": handed, **over}


def _reach(states: dict, w: ap.World) -> stage_audit_pass.AuditReach:
    base = w.reach()
    order = ["b1", "b2", "b3", "b4", "b5"]
    return stage_audit_pass.AuditReach(
        base.start,
        base.claim,
        base.end,
        base.head,
        base.merged_since,
        pr_state=lambda n: states.get(n),
        older=lambda a, b: order.index(a) < order.index(b),
    )


def test_a_closed_unmerged_handed_pr_moves_read_from_back_and_a_merged_one_drops_with_read_from_kept(store):
    store.put_audit("t", "docs", _ended("b5", [{"pr": 7, "read_from": "b2"}, {"pr": 8, "read_from": "b4"}]))
    w = ap.World(merged=0)
    (got,) = stage_audit_pass.audit_pass(store, ap.facts(), _reach({7: "MERGED", 8: "CLOSED"}, w))
    run = store.audit("t", "docs")
    assert run["read_from"] == "b4" and "handed" not in run and got.act is None
    store.put_audit("t", "docs", _ended("b5", [{"pr": 7, "read_from": "b2"}, {"pr": 9, "read_from": "b3"}]))
    stage_audit_pass.audit_pass(store, ap.facts(), _reach({7: "MERGED", 9: "OPEN"}, w))
    run = store.audit("t", "docs")
    assert run["read_from"] == "b5" and run["handed"] == [{"pr": 9, "read_from": "b3"}]


def test_a_closed_items_read_from_that_is_not_older_leaves_read_from(store):
    store.put_audit("t", "docs", _ended("b2", [{"pr": 7, "read_from": "b4"}], given_back=6))
    stage_audit_pass.audit_pass(store, ap.facts(), _reach({7: "CLOSED"}, ap.World(merged=0)))
    run = store.audit("t", "docs")
    assert run["read_from"] == "b2" and "handed" not in run and run["given_back"] == 6


def test_handed_prs_are_not_acted_on_while_a_run_holds_the_lease_or_is_measured(store):
    held = {**_ended("b5", [{"pr": 8, "read_from": "b2"}]), "holder": "s-1"}
    store.put_audit("t", "docs", held)
    stage_audit_pass.audit_pass(store, ap.facts(sessions={"s-1": ap.session("s-1")}), _reach({8: "CLOSED"}, ap.World()))
    assert store.audit("t", "docs")["read_from"] == "b5" and store.audit("t", "docs")["handed"]
    for word in ("queued", "running"):
        store.put_audit("t", "docs", _ended("b5", [{"pr": 8, "read_from": "b2"}], measure=word))
        stage_audit_pass.audit_pass(store, ap.facts(), _reach({8: "CLOSED"}, ap.World(merged=0)))
        assert store.audit("t", "docs")["read_from"] == "b5", word


def _old_copy_ended(outcome: str = "nothing-found") -> dict:
    """A run started under TD-3037's code (base b5, reading from b1) and ended by a copy older than it, after a
    rollback: the old end writes `ended` and leaves `read_from` as the start set it (TD-3122)."""
    run = stage_audit.started("s-1", "b5", ap.NOW, read_from="b1")
    return {**stage_audit.finished(run, outcome, "r", ap.NOW), "read_from": "b1"}


@pytest.mark.parametrize("outcome", ["findings-filed", "nothing-found"])
def test_a_read_end_an_old_copy_wrote_reads_from_its_base_at_the_next_start(store, outcome):
    old = _old_copy_ended(outcome)
    assert stage_audit.read_from_of(old) == "b5", "the base of the run that read its range, not the start's read_from"
    store.put_audit("t", "docs", old)
    (got,) = stage_audit_pass.audit_pass(store, ap.facts(), _reach({}, ap.World(head="b6", merged=20)))
    run = store.audit("t", "docs")
    assert got.act.name == "start" and got.made.made
    assert (run["read_from"], run["base"]) == ("b5", "b6"), "the next run reads b5..b6, not b1..b6"


def test_an_other_or_lost_end_an_old_copy_wrote_keeps_its_read_from():
    run = stage_audit.started("s-1", "b5", ap.NOW, read_from="b1")
    assert stage_audit.read_from_of(stage_audit.finished(run, "other", "why", ap.NOW)) == "b1"
    rested = stage_audit.rested(run, stage_audit.AuditAct("rest", "lost"), "b9", ap.NOW)
    assert stage_audit.read_from_of(rested) == "b1"


def test_a_range_given_back_after_a_read_end_is_marked_and_the_next_start_reads_from_it(store):
    store.put_audit("t", "docs", _ended("b5", [{"pr": 8, "read_from": "b2"}]))
    stage_audit_pass.audit_pass(store, ap.facts(), _reach({8: "CLOSED"}, ap.World(merged=0)))
    run = store.audit("t", "docs")
    assert (run["read_from"], run["given_back"]) == ("b2", 8) and stage_audit.read_from_of(run) == "b2"
    (got,) = stage_audit_pass.audit_pass(store, ap.facts(), _reach({}, ap.World(head="b6", merged=20)))
    run = store.audit("t", "docs")
    assert got.made.made and (run["read_from"], run["base"]) == ("b2", "b6") and "given_back" not in run


def test_an_old_copys_read_end_with_a_handed_pr_closed_gives_back_against_its_base(store):
    store.put_audit("t", "docs", {**_old_copy_ended(), "handed": [{"pr": 8, "read_from": "b3"}]})
    stage_audit_pass.audit_pass(store, ap.facts(), _reach({8: "CLOSED"}, ap.World(merged=0)))
    run = store.audit("t", "docs")
    assert (run["read_from"], run["given_back"]) == ("b3", 8), "b3 is older than the base b5, not than b1"


def test_a_start_carries_the_handed_items_to_the_new_run(store):
    store.put_audit("t", "docs", _ended("b5", [{"pr": 9, "read_from": "b3"}]))
    w = ap.World(head="b6", merged=20)
    (got,) = stage_audit_pass.audit_pass(store, ap.facts(), _reach({9: "OPEN"}, w))
    run = store.audit("t", "docs")
    assert got.made.made and run["handed"] == [{"pr": 9, "read_from": "b3"}] and run["read_from"] == "b5"


def test_the_pass_counts_with_the_audits_touching(store):
    store.put_audit("t", "docs", _ended("b1", []))
    seen = []
    w = ap.World(merged=0)
    base = w.reach()
    reach = stage_audit_pass.AuditReach(
        base.start, base.claim, base.end, base.head, lambda b, t=None: seen.append((b, t)) or 0
    )
    f = ap.facts()
    f.docs["t"]["audits"][0]["touching"] = ["src/**"]
    stage_audit_pass.audit_pass(store, f, reach)
    assert seen == [("b5", ["src/**"])]


# -- the Flows page ---------------------------------------------------------------------------------------------------

TOUCH_DRIVE = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const audit = { name: "Docs", model: "opus", every: "20 merged-pull-requests", brief: "docs",
  touching: ["!docs/ledger/**"], coverage: { tools: [{ name: "py" }] }, batch: { by: "cause", max: 5 } };
const doc = { format: 3, name: "one", stages: [{ name: "Build", does: "build", model: "opus", takes: "any", "work-pushed": "merge" }], audits: [audit] };
el("flowsdata").textContent = JSON.stringify({ flows: [{ name: "one", place: "own", version: "v1", text: "", problems: [], info: [], doc }], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
const checks = [];
global.fetch = async (path, o) => {
  const body = JSON.parse(o.body);
  if (path === "/api/flows/check") checks.push(body.doc);
  return { ok: true, json: async () => (path === "/api/flows/check" ? { problems: [], info: [], text: "t" } : { version: "v2" }) };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const page = el("flowspage"), main = el("flmain");
const settle = () => new Promise((r) => setTimeout(r, 260));
const change = (dataset, value) => page.on.change({ target: { closest: () => ({ dataset, value, tagName: "INPUT" }) } });
const out = {};
(async () => {
  await settle();
  out.box = /id="at-0"[^>]*value="!docs\/ledger\/\*\*"/.test(main.innerHTML);
  change({ fl: "touching", ai: "0" }, " src/**, !docs/ledger/** ,, "); await settle();
  out.after_touching = checks[checks.length - 1].audits[0];
  change({ fl: "unit", ai: "0" }, "hours"); await settle();
  out.after_unit = checks[checks.length - 1].audits[0];
  out.box_gone = !main.innerHTML.includes('id="at-0"');
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def test_the_flows_page_edits_touching_keeps_the_keys_it_does_not_draw_and_drops_touching_for_hours(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page is JavaScript, and nothing else runs it")
    probe = tmp_path / "drive.js"
    probe.write_text(TOUCH_DRIVE, encoding="utf-8")
    js = Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["box"]
    a = got["after_touching"]
    assert a["touching"] == ["src/**", "!docs/ledger/**"]
    assert a["coverage"] == {"tools": [{"name": "py"}]} and a["batch"] == {"by": "cause", "max": 5}
    b = got["after_unit"]
    assert b["every"] == "20 hours" and "touching" not in b and b["coverage"] == a["coverage"]
    assert got["box_gone"]


# an audit's `batch:`, `fixes:` and `coverage:` drawn as one read-only line under its row (§4.5a *Flows page: Audits*,
# TD-3089): on an editable flow and a read-only one alike, each part only where its key is set, none where none is
KEYS_DRIVE = r"""
const fs = require("fs");
const els = {};
const el = (id) => els[id] || (els[id] = { id, innerHTML: "", textContent: "", hidden: false, dataset: {}, on: {},
  addEventListener(t, f) { this.on[t] = f; } });
const all = { name: "Docs", model: "opus", every: "20 merged-pull-requests", brief: "docs",
  batch: { by: "cause", max: 5 }, fixes: { paths: ["docs/design/**"], to: "Review" },
  coverage: { tools: [{ name: "py", paths: ["src/**"], run: "x", format: "cobertura" }] } };
const none = { name: "Plain", model: "opus", every: "1 days", brief: "docs" };
const half = { name: "Half", model: "opus", every: "1 days", brief: "docs", batch: { findings: 15, files: 3 }, list: 5, fixes: { paths: ["a/**", "b.md"], to: "Review" } };
const stages = [{ name: "Build", does: "build", model: "opus", takes: "any", "work-pushed": "Review" },
  { name: "Review", does: "review", model: "opus", ship: "merge" }];
const doc = { format: 3, name: "one", stages, audits: [all, none, half] };
const row = (place) => ({ name: "one", place, version: "v1", text: "", problems: [], info: [], doc: JSON.parse(JSON.stringify(doc)) });
el("flowsdata").textContent = JSON.stringify({ flows: [row("own"), { ...row("org"), name: "two" }], models: ["opus"], briefs: {} });
global.document = { getElementById: el };
global.AO = { help: (key) => `help:${key}` };  // helps.js (TD-3298): the page's sentences by key
const checks = [];
global.fetch = async (path, o) => {
  const body = JSON.parse(o.body);
  if (path === "/api/flows/check") checks.push(body.doc);
  return { ok: true, json: async () => (path === "/api/flows/check" ? { problems: [], info: [], text: "t" } : { version: "v2" }) };
};
eval(fs.readFileSync(process.argv[2], "utf8"));
const page = el("flowspage"), main = el("flmain");
const press = (dataset) => page.on.click({ target: { closest: (q) => (q === "[data-fl]" ? { dataset, tagName: "BUTTON" } : null), tagName: "BUTTON" } });
const change = (dataset, value) => page.on.change({ target: { closest: () => ({ dataset, value, tagName: "INPUT" }) } });
const text = (h) => h.replace(/<[^>]+>/g, " ").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
const lines = () => main.innerHTML.split('class="flarow').slice(1).map((r) => {
  const m = /<div class="flsub flkeys">(.*?)<\/div>/.exec(r); return m ? text(m[1]) : null; });
const settle = () => new Promise((r) => setTimeout(r, 260));
const out = {};
(async () => {
  press({ fl: "pick", id: "own//one" }); await settle();
  out.own = lines();
  out.own_inputs = /id="am-0"/.test(main.innerHTML);
  change({ fl: "every", ai: "0" }, "30"); await settle();
  out.saved = checks[checks.length - 1].audits;
  press({ fl: "pick", id: "org//two" }); await settle();
  out.ro = lines();
  out.ro_inputs = /id="am-0"/.test(main.innerHTML);
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""  # noqa: E501


def test_the_flows_page_draws_an_audits_batch_fixes_and_coverage_on_one_read_only_line_and_a_save_keeps_them(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed: the page is JavaScript, and nothing else runs it")
    probe = tmp_path / "drive.js"
    probe.write_text(KEYS_DRIVE, encoding="utf-8")
    js = Path(app_mod.__file__).parent / "static" / "flows.js"
    run = subprocess.run([node, str(probe), str(js)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    both = "up to 5 findings in 3 files an entry · fixes docs/design/** · coverage: 1 tool"
    want = [both, None, "up to 15 findings in 3 files an entry · fixes a/**, b.md · one list, at most 5"]
    assert got["own_inputs"] and not got["ro_inputs"]
    assert got["own"] == want and got["ro"] == want
    a, n, h = got["saved"]
    assert a["every"] == "30 merged-pull-requests"
    assert a["batch"] == {"by": "cause", "max": 5} and a["fixes"] == {"paths": ["docs/design/**"], "to": "Review"}
    assert a["coverage"]["tools"][0]["name"] == "py"
    assert h["batch"] == {"findings": 15, "files": 3}
    assert not {"batch", "fixes", "coverage"} & set(n) and h["fixes"] == {"paths": ["a/**", "b.md"], "to": "Review"}
    assert h["list"] == 5


def test_a_handed_pr_closed_unmerged_is_still_read_once_the_audit_is_turned_off(store):
    store.put_audit("t", "docs", _ended("b5", [{"pr": 8, "read_from": "b2"}]))
    w = ap.World(merged=0)
    stage_audit_pass.audit_pass(store, ap.facts("never"), _reach({8: "CLOSED"}, w))
    run = store.audit("t", "docs")
    assert run["read_from"] == "b2" and "handed" not in run and w.started == []
