"""The gate, agent-cadence's `check_cadence.py` (design §5 *The seams*, TD-1011): how its output is read and
which script a checkout's gate is. The stage merge, the sync merge and the home's own merges run it."""

from __future__ import annotations

import json

from sessionorc import cadence

PASS = {"verdict": "pass", "failed": []}
FAIL = {"verdict": "fail", "failed": ["review", "ledger"]}


def _script_json(number: int, verdict: str, **rows: str) -> str:
    listed = [{"rule": k, "status": v, "detail": "never read"} for k, v in rows.items()]
    one = {"pr": number, "state": "OPEN", "rows": listed, "verdict": verdict}
    return json.dumps({"prs": [one], "verdict": verdict})


def test_the_scripts_json_is_read_by_rule_and_never_by_detail():
    got = cadence.parse(_script_json(842, "fail", pr="pass", review="fail", ci="pass", ledger="fail"), 842)
    assert got == FAIL
    assert cadence.parse(_script_json(842, "pass", pr="pass"), 842) == PASS
    assert cadence.parse(_script_json(842, "unknown", ci="unknown"), 842) == {"verdict": "unknown", "failed": []}
    for bad in ("", "not json", "[]", _script_json(7, "pass"), _script_json(842, "maybe")):
        assert cadence.parse(bad, 842) is None, bad


def test_no_script_is_no_reading(tmp_path):
    assert not cadence.has_script(tmp_path) and cadence.check(tmp_path, 1) is None
    assert not cadence.has_script(tmp_path / "not-here")


def test_the_gate_is_the_script_and_no_key_and_under_files_in_agent_cadences_source(tmp_path):
    """TD-1011, §5 *The seams*: the gate is agent-cadence's script where the checkout holds it, None
    otherwise; a `gate:` key is read by nothing; agent-cadence's own source runs the one under `files/`."""
    assert cadence.gate(tmp_path) is None and cadence.gate(tmp_path / "not-here") is None
    (tmp_path / ".shiftlead.yml").write_text("gate: 'true'\n")
    assert cadence.gate(tmp_path) is None and cadence.check(tmp_path, 1) is None, "a gate: key is no gate"
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "check_cadence.py").write_text("# here\n")
    assert cadence.gate(tmp_path) == "python3 scripts/check_cadence.py --pr {pr} --json"
    src = tmp_path / "agent-cadence"
    (src / "files" / "scripts").mkdir(parents=True)
    (src / "sync.sh").write_text("#!/bin/sh\n")
    (src / "scripts").mkdir()
    (src / "scripts" / "check_cadence.py").write_text("# not the source's\n")
    assert cadence.is_source(src) and cadence.gate(src) is None, "the source's gate is under files/ alone"
    (src / "files" / "scripts" / "check_cadence.py").write_text(
        "import json, sys\nprint(json.dumps({'prs': [{'pr': int(sys.argv[2]), 'verdict': 'pass', 'rows': []}]}))\n"
    )
    assert cadence.gate(src) == "python3 files/scripts/check_cadence.py --pr {pr} --json"
    assert cadence.check(src, 7) == {"verdict": "pass", "failed": []}, "run from files/ in the source"
