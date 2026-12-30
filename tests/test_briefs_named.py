"""TD-2531 (design §4.9d *Where a switched team's repo rules are named*, *What this repo names*): every live file
under `docs/briefs/` is given to a session — named by `.shiftlead.yml`'s `roles:` or by an audit its `flows:` adds
— or read because a named brief says to read it, or it is archived; and each file `roles:` names exists. TD-2532:
the tech lead's primer is named too, by `roles.techlead.primer`, and the loader reads it as named (design §4.9d
*The tech lead's primer*)."""

import json
import os
import pathlib
import re
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from shiftlead import repoconfig

ROOT = pathlib.Path(__file__).parents[1]
BRIEFS = ROOT / "docs" / "briefs"

# TD-2837 deletes `docs/briefs/director.md`, a brief for a director of managers that was never built, and removes this
# exception with it; until then it stands neither named nor archived (design §4.9d *What this repo names*).
NOT_YET_GONE = {"director.md"}


def _named() -> dict[str, str]:
    """Each role's `brief:` in `.shiftlead.yml`, by role."""
    roles = (yaml.safe_load((ROOT / ".shiftlead.yml").read_text(encoding="utf-8")) or {}).get("roles") or {}
    return {r: v["brief"] for r, v in roles.items() if isinstance(v, dict) and isinstance(v.get("brief"), str)}


def _primer() -> str | None:
    """`roles.techlead.primer` in `.shiftlead.yml`, as written."""
    roles = (yaml.safe_load((ROOT / ".shiftlead.yml").read_text(encoding="utf-8")) or {}).get("roles") or {}
    return (roles.get("techlead") or {}).get("primer")


def _audit_briefs() -> dict[str, str]:
    """Each audit `.shiftlead.yml`'s `flows:` adds (a block with a `name:`, TD-4124) that names its brief by a path,
    by `<flow>.<audit>`."""
    flows = (yaml.safe_load((ROOT / ".shiftlead.yml").read_text(encoding="utf-8")) or {}).get("flows") or {}
    return {
        f"{flow}.{key}": a["brief"]
        for flow, block in flows.items()
        for key, a in ((block or {}).get("audits") or {}).items()
        if isinstance(a, dict) and a.get("name") and str(a.get("brief", "")).endswith(".md")
    }


def _first_reads(brief: str) -> set[str]:
    """The files under `docs/briefs/` that `brief` tells its session to read: the paths in its *First reads*
    paragraph, not any mention (a brief that names a file to update sends nobody to read it)."""
    paras = (BRIEFS / brief).read_text(encoding="utf-8").split("\n\n")
    reads = " ".join(p for p in paras if p.lstrip().startswith("**First reads"))
    return {p.name for p in BRIEFS.glob("*.md") if f"docs/briefs/{p.name}" in reads}


@pytest.mark.unit
def test_each_role_this_repo_runs_names_its_file_and_each_named_file_exists():
    named = _named()
    assert named == {
        "designer": "docs/briefs/designer-ao-1.md",
        "grinder": "docs/briefs/builder.md",
        "reviewer": "docs/briefs/reviewer.md",
        "auditor": "docs/briefs/auditor.md",
    }
    for role, rel in named.items():
        assert (ROOT / rel).is_file(), f"roles.{role}.brief names {rel}, which is not in the repo"


@pytest.mark.unit
def test_the_added_audits_name_their_briefs_and_each_exists():
    named = _audit_briefs()
    assert named == {
        "design-wise.friction-audit": "docs/briefs/friction-audit.md",
        "design-wise.tools-audit": "docs/briefs/tools-audit.md",
    }
    for audit, rel in named.items():
        assert (ROOT / rel).is_file(), f"flows.{audit}.brief names {rel}, which is not in the repo"


@pytest.mark.unit
def test_every_live_brief_is_named_or_read_because_a_named_one_says_so():
    rels = [*_named().values(), _primer(), *_audit_briefs().values()]
    named = {pathlib.Path(rel).name for rel in rels if rel}
    sent = {name for n in named for name in _first_reads(n)}
    live = {p.name for p in BRIEFS.glob("*.md")} - {"README.md"}
    loose = live - named - sent - NOT_YET_GONE
    assert not loose, f"given to no session, read by none, not archived: {sorted(loose)}"
    # the primer, given to the tech lead by `roles.techlead.primer`, and a designer's first read besides
    assert "techlead-context.md" in named
    assert "techlead-context.md" in _first_reads("designer-ao-1.md")


@pytest.mark.unit
def test_the_tech_leads_primer_is_named_and_the_loader_reads_it_as_named():
    # TD-2532: `.shiftlead.yml` names the primer, and the loader gives the tech lead's `{context}` that path
    assert _primer() == "docs/briefs/techlead-context.md"
    role = repoconfig.resolve_role(repoconfig.load(ROOT), "techlead")
    assert role.primer == "docs/briefs/techlead-context.md"
    assert role.primer_path() == "docs/briefs/techlead-context.md"
    assert not role.primer_missing()


@pytest.mark.unit
def test_the_readme_lists_each_live_brief_and_what_archive_holds():
    readme = (BRIEFS / "README.md").read_text(encoding="utf-8")
    for p in BRIEFS.glob("*.md"):
        if p.name not in {"README.md", *NOT_YET_GONE}:
            assert f"| `{p.name}` |" in readme, p.name
    for gone in ("grinder-ao-1.md", "grinder-ao-2.md", "manager-ao-1.md", "docs-audit.md", "test-audit.md"):
        assert (BRIEFS / "archive" / gone).is_file() and not (BRIEFS / gone).exists(), gone
        assert f"`{gone}`" in readme, gone


def test_both_briefs_name_the_check_and_its_widths():
    """design §4.9b *A UI change is verified by its builder* (TD-3170)."""
    for name in ("builder.md", "reviewer.md"):
        text = (ROOT / "docs" / "briefs" / name).read_text(encoding="utf-8")
        line = next((ln for ln in text.splitlines() if "scripts/page_widths.py" in ln), "")
        assert "UI check" in line and "360, 721 and 1101 px" in line, name
        assert all(w in line for w in ("a phone", "the middle", "a desk")), name


def _snippet(holding: str, brief: str = "friction-audit.md") -> str:
    """The one `sh` block of `brief` (an audit's) that holds `holding`, its indentation as written."""
    text = (BRIEFS / brief).read_text(encoding="utf-8")
    [block] = [b for b in re.findall(r"^```sh\n(.*?)^```$", text, re.M | re.S) if holding in b]
    return block


def _state_repo(tmp_path: pathlib.Path, versions: list[tuple[str, dict]]) -> pathlib.Path:
    """A clone whose origin's `shiftlead/state` holds each (record, content) of `versions`, a commit each."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    env["GIT_COMMITTER_EMAIL"] = "t@t"
    origin, clone = tmp_path / "origin", tmp_path / "clone"

    def git(*args: str, cwd: pathlib.Path = origin) -> None:
        subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)

    origin.mkdir()
    git("init", "-q", "-b", "shiftlead/state")
    for rel, content in versions:
        (origin / rel).parent.mkdir(parents=True, exist_ok=True)
        (origin / rel).write_text(json.dumps(content), encoding="utf-8")
        git("add", rel)
        git("commit", "-q", "--allow-empty", "-m", rel)
    git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    return clone


def _sh(script: str, cwd: pathlib.Path) -> str:
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, check=False).stdout


@pytest.mark.unit
def test_the_friction_briefs_first_window_command_gives_the_oldest_read_from(tmp_path):
    # TD-4125: the record's oldest `read_from`, not the one it holds now; a version with none is passed over
    rec = "audits/ao-grind/friction-audit.json"
    clone = _state_repo(
        tmp_path, [(rec, {"holder": "x"}), (rec, {"read_from": "first"}), (rec, {"read_from": "later"})]
    )
    script = _snippet(".read_from").replace("<team>", "ao-grind")
    assert _sh(script, clone) == "first\n"
    assert _sh(script.replace("ao-grind", "no-such-team"), clone) == ""


@pytest.mark.unit
def test_the_friction_briefs_reasons_command_lists_every_teams_ends_of_30_days_and_says_when_it_failed(tmp_path):
    def ended(days: int, reason: str) -> dict:
        at = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"ended": {"at": at, "by": "s", "outcome": "nothing-found", "reason": reason}}

    a, b = "audits/ao-grind/friction-audit.json", "audits/gone-team/friction-audit.json"
    old, first = ended(31, "too old"), ended(20, "first")
    versions = [(a, old), (a, first), (a, {"holder": "x"}), (b, ended(10, "second")), (b, first)]
    clone = _state_repo(tmp_path, [*versions, ("audits/ao-grind/code-audit.json", ended(1, "another audit"))])
    script = _snippet("PIPESTATUS")
    lines = _sh(script, clone).splitlines()
    assert [ln.split(": ", 1)[1] for ln in lines[:-1]] == ["first", "second"]
    assert lines[-1] == "status: 0 0 0 0"
    subprocess.run(["git", "remote", "set-url", "origin", str(tmp_path / "nowhere")], cwd=clone, check=True)
    failed = _sh(script, clone).splitlines()
    assert len(failed) == 1 and failed[0] != "status: 0 0 0 0"


@pytest.mark.unit
def test_the_friction_reasons_form_is_the_designs_and_counts_the_entries_added_to():
    # TD-4125: the home refuses an end that adds to an open entry and does not name it, so the form has a part for it
    forms = []
    for path in (BRIEFS / "friction-audit.md", ROOT / "docs" / "design" / "4.7-cli.md"):
        [form] = re.findall(r"`(filed <n>: <ids>;[^`]*)`", path.read_text(encoding="utf-8"))
        forms.append(" ".join(form.split()))
    assert forms[0] == forms[1]
    assert forms[0].startswith("filed <n>: <ids>; added <n>: <ids>; sent <n>:")


@pytest.mark.unit
def test_the_tools_briefs_reasons_command_lists_one_teams_ends_oldest_first_and_says_when_it_failed(tmp_path):
    # TD-4291: the version that last passed, and what the run before said, are read from this audit's record alone
    def ended(at: str, reason: str) -> dict:
        return {"ended": {"at": at, "by": "s", "outcome": "nothing-found", "reason": reason}}

    rec = "audits/ao-grind/tools-audit.json"
    first, second = ended("2026-01-01T00:00:00Z", "first"), ended("2026-01-08T00:00:00Z", "second")
    versions = [(rec, first), (rec, {"holder": "x"}), (rec, second), ("audits/other/tools-audit.json", first)]
    clone = _state_repo(tmp_path, versions)
    script = _snippet("PIPESTATUS", "tools-audit.md").replace("<team>", "ao-grind")
    assert _sh(script, clone).splitlines() == [
        "2026-01-01 nothing-found: first",
        "2026-01-08 nothing-found: second",
        "status: 0 0",
    ]
    subprocess.run(["git", "remote", "set-url", "origin", str(tmp_path / "nowhere")], cwd=clone, check=True)
    failed = _sh(script, clone).splitlines()
    assert len(failed) == 1 and failed[0] != "status: 0 0"


@pytest.mark.unit
def test_the_tools_briefs_tries_each_tool_twice_over_on_its_test_login_under_its_own_bound(tmp_path):
    # TD-4291: the block run with stubs for `pdm` and `timeout`, so each try's command is what the brief writes
    stubs = tmp_path / "bin"
    stubs.mkdir()
    (stubs / "timeout").write_text('#!/bin/sh\necho "timeout $1 $2 $3"; shift 3; exec "$@"\n')
    (stubs / "pdm").write_text('#!/bin/sh\necho "pdm $*"; case "$*" in *--smoke*) exit 1;; esac\n')
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "SHIFTLEAD_SCRATCH": str(tmp_path / "s")}
    out = subprocess.run(
        ["bash", "-c", _snippet("gemini-walk", "tools-audit.md")], env=env, capture_output=True, text=True, check=True
    ).stdout
    log = tmp_path / "s" / "tools"
    assert (log / "status").read_text().splitlines() == [
        "gemini-walk: exit 0",
        "gemini-smoke: exit 1",
        "grok-walk: exit 0",
        "grok-smoke: exit 1",
    ]
    assert (log / "grok-smoke.log").read_text().splitlines() == [
        "timeout -k 120 2700",
        "pdm run conformance grok --profile grok-conformance --smoke",
    ]
    assert "gemini-walk: exit 0" in out
