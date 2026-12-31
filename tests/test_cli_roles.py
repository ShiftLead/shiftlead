"""`ao new --role` and `ao roles` (design §4.7, §4.8, §5): what the preset and the repo's
`.shiftlead.yml` fill in, with the RPC mocked — the agent's side of `create` is tested elsewhere."""

import json
import re

import pytest

from shiftlead import cli

pytestmark = pytest.mark.unit

ORC = "ao-repo-orc"
FLEET = [
    {"id": ORC, "name": "orc", "state": "idle", "dir": "", "repo": "", "capabilities": ["control"]},
    {"id": "ao-repo-w1", "name": "w1", "state": "idle", "dir": "", "repo": ""},
]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # A temp SHIFTLEAD_HOME or `orgmod.load()` reads the machine's real `~/.shiftlead/org.yml`, whose
    # `roles:` overlay would change every source label here (found 2026-09-13, once one existed).
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    (tmp_path / ".git").mkdir()
    for s in FLEET:
        s["dir"] = s["repo"] = str(tmp_path)
    calls: list[tuple[str, dict]] = []

    def fake_call(method, **params):
        calls.append((method, params))
        if method == "list":
            return FLEET
        if method == "last_login":
            return {"claude-code": "claude-code:test"}
        if method == "create":
            return {"id": "ao-repo-new", "name": params["name"], "adapter": params["adapter"], "dir": params["dir"],
                    "controllers": params.get("controllers") or [], "previous_run": None}  # fmt: skip
        raise AssertionError(method)

    monkeypatch.setattr(cli, "call_sync", fake_call)
    monkeypatch.chdir(tmp_path)
    return tmp_path, calls


SHAPES = [pytest.param(False, marks=pytest.mark.first_shape, id="before"), pytest.param(True, id="after")]


def created(calls):
    return next(p for m, p in calls if m == "create")


@pytest.mark.parametrize("cut", SHAPES)
def test_role_fills_brief_lane_grants_profile_and_the_record(repo, capsys, cut):
    root, calls = repo
    (root / ".shiftlead.yml").write_text("roles: {grinder: {profile: grind}}\nledger: docs/debt.md\n")
    assert cli.main(["new", "g1", "--role", "grinder", "--lane", "TD-027,TD-019"]) == 0
    p = created(calls)
    assert p["role"] == "grinder" and p["lane"] == ["TD-027", "TD-019"] and p["capabilities"] == []
    assert p["ledger"] == "docs/debt.md"
    assert cut or p["profile"] == "grind"  # after the cut-over a session is launched on a login
    assert "## Lane: TD-027, TD-019" in p["prompt"] and p["controllers"] == []
    assert "starts with no controller" in capsys.readouterr().out  # the no-controller line still prints

    calls.clear()
    # the flags win: --profile, --prompt, --lane; --grant adds to the preset's grants
    profile = [] if cut else ["-p", "paul"]
    assert cli.main(["new", "o1", "--role", "manager", *profile, "--prompt", "hi", "--grant", "control"]) == 0
    p = created(calls)
    assert p["prompt"] == "hi" and p["capabilities"] == ["control"]
    assert cut or p["profile"] == "paul"
    assert p["role"] == "manager" and p["lane"] == []

    calls.clear()
    assert cli.main(["new", "h1", "--role", "hunter"]) == 0
    assert created(calls)["lane"] == ["free"] and "## Area: free" in created(calls)["prompt"]

    calls.clear()
    assert cli.main(["new", "p1"]) == 0  # no role: nothing filled, as before
    p = created(calls)
    assert p["role"] == "" and p["prompt"] is None and p["capabilities"] == [] and p["ledger"] == "docs/debt.md"


def test_old_role_names_are_unknown_and_techlead_starts_the_go_between(repo, capsys):
    """TD-107: `--role orchestrator` and `--role lead` are unknown roles like any other word — the
    renamed-roles table is gone, nothing is started. `--role techlead` starts the go-between
    (TD-075 step 1), with no grant and its brief saying it has no seat to name."""
    _, calls = repo
    for old in ("orchestrator", "lead"):
        calls.clear()
        assert cli.main(["new", f"o-{old}", "--role", old]) != 0
        assert not [c for c in calls if c[0] == "create"]
        assert f"unknown role '{old}'" in capsys.readouterr().err
    calls.clear()
    assert cli.main(["new", "t1", "--role", "techlead"]) == 0
    p = created(calls)
    assert p["role"] == "techlead" and p["capabilities"] == [] and "**techlead**" in p["prompt"]
    assert "{techlead}" not in p["prompt"] and "$SHIFTLEAD_SESSION" in p["prompt"]


def test_grant_orchestrate_on_the_command_line_is_refused(repo, capsys):
    """TD-107: `orchestrate`, the old name of `control`, is no longer a choice of `--grant`."""
    _, calls = repo
    with pytest.raises(SystemExit):
        cli.main(["new", "o3", "--grant", "orchestrate"])
    assert not [c for c in calls if c[0] == "create"]
    assert "invalid choice: 'orchestrate'" in capsys.readouterr().err


def test_controllers_default_from_the_role_then_the_repo_and_names_resolve(repo, capsys):
    root, calls = repo
    (root / ".shiftlead.yml").write_text("controllers: [orc]\nroles: {hunter: {controllers: [w1]}}\n")
    assert cli.main(["new", "g1", "--role", "grinder"]) == 0
    assert created(calls)["controllers"] == [ORC]  # the repo's, resolved from the name to the id
    assert "starts with no controller" not in capsys.readouterr().out
    calls.clear()
    assert cli.main(["new", "h1", "--role", "hunter"]) == 0
    assert created(calls)["controllers"] == ["ao-repo-w1"]  # the preset's own list wins over the repo's
    calls.clear()
    assert cli.main(["new", "x", "--controller", "ao-other-id"]) == 0
    assert created(calls)["controllers"] == ["ao-other-id"]  # --controller given: the config is not consulted
    calls.clear()
    assert cli.main(["shell", "s"]) == 0
    assert created(calls)["controllers"] == [] and created(calls)["role"] == ""  # a shell asks for nothing


def test_a_configured_controller_that_is_not_running_is_skipped_not_refused(repo, capsys):
    """Design §4.8: a stale `controllers:` default must not block every start in the repo — each
    name that does not resolve is dropped with one line, and the no-controller line prints when
    none remain. An explicit `--controller` naming an unknown session is still an error."""
    root, calls = repo
    (root / ".shiftlead.yml").write_text("controllers: [ghost-orc, orc]\nroles: {hunter: {controllers: [gone]}}\n")
    assert cli.main(["new", "g1"]) == 0
    out, err = capsys.readouterr()
    assert err.strip() == "controllers: `ghost-orc` from .shiftlead.yml (repo) is not running — skipped"
    assert created(calls)["controllers"] == [ORC] and "starts with no controller" not in out
    calls.clear()
    assert cli.main(["new", "h1", "--role", "hunter"]) == 0
    out, err = capsys.readouterr()
    assert err.strip() == "controllers: `gone` from .shiftlead.yml (role hunter) is not running — skipped"
    assert created(calls)["controllers"] == [] and "starts with no controller: nobody may act on it" in out
    calls.clear()
    assert cli.main(["new", "x", "--controller", "ghost-orc"]) == 1
    assert "no session named ghost-orc" in capsys.readouterr().err
    assert not [m for m, _ in calls if m == "create"]


def test_a_role_with_an_empty_controllers_list_means_nobody_not_the_repo_default(repo, capsys):
    """`controllers: []` on a preset is a deliberate *nobody* (the module docstring's own example),
    which a truth test cannot tell from a preset that never mentioned controllers — so the repo's
    default must not fill it in. Found by the review of PR #116."""
    root, calls = repo
    (root / ".shiftlead.yml").write_text("controllers: [orc]\nroles: {hunter: {controllers: []}}\n")
    assert cli.main(["new", "h1", "--role", "hunter"]) == 0
    out, _ = capsys.readouterr()
    assert created(calls)["controllers"] == [] and "starts with no controller: nobody may act on it" in out
    calls.clear()
    assert cli.main(["new", "g1", "--role", "grinder"]) == 0  # says nothing → the repo's list applies
    assert created(calls)["controllers"] == [ORC]


def test_an_unknown_role_or_grant_is_an_error_naming_it(repo, capsys):
    root, calls = repo
    assert cli.main(["--json", "new", "g1", "--role", "sage"]) == 1
    assert json.loads(capsys.readouterr().out)["error"].startswith("unknown role 'sage' — no preset")
    (root / ".shiftlead.yml").write_text("roles: {grinder: {grants: [fly]}}\n")
    assert cli.main(["new", "g1", "--role", "grinder"]) == 1
    assert "grants: unknown grant 'fly'" in capsys.readouterr().err


def test_ao_roles_lists_built_ins_and_the_repo_overrides_marking_the_source(repo, capsys):
    root, calls = repo
    assert cli.main(["roles"]) == 0
    out = capsys.readouterr().out
    assert (
        out.startswith("roles: built-in only")
        and re.search(r"^manager +\[built-in\]", out, re.M)
        and "grants: control" in out
    )
    (root / ".shiftlead.yml").write_text(
        "controllers: [orc]\nroles:\n  grinder: {profile: grind, brief: docs/briefs/g.md}\n  inspector: {lane: [ui]}\n"
    )
    d = root / ".shiftlead" / "roles" / "inspector"  # a `roles:` key overlays a definition (§4.9c)
    d.mkdir(parents=True)
    (d / "role.yml").write_text("{}\n")
    (d / "template.md").write_text("# inspector\n")
    assert cli.main(["roles"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"roles from {root / '.shiftlead.yml'}"
    # the name column is as wide as the longest role's name
    assert re.search(
        r"^grinder +\[built-in \+ repo\]  lane: free-pick  grants: none  profile: grind  controllers: orc", out, re.M
    )
    assert "brief: docs/briefs/g.md" in out and re.search(r"^inspector +\[repo role \+ repo\]  lane: ui", out, re.M)
    # the fact-check seat (design §4.9b *The fact-check*, TD-1212): a built-in seat with its label
    assert re.search(r"^fact-checker +\[built-in\]  lane: -  grants: none", out, re.M) and "label: Fact-check" in out
    assert "label: Grinder" in out and "label: Inspector" in out  # what the page shows (design §4.8 *The names*)
    # when to message it (design §4.8, TD-171): its own line under the role's, where a role has one
    assert "  message: its own card only: the entry it holds, a finding on its PR" in out
    assert cli.main(["roles", "--json", "-d", str(root)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["controllers"] == ["orc"] and [r["name"] for r in data["roles"]][-1] == "inspector"
    assert next(r for r in data["roles"] if r["name"] == "plain")["message"] is None
    assert next(r for r in data["roles"] if r["name"] == "grinder")["source"] == "built-in + repo"
    # a role carries no prompts (design §4.8, TD-3248): a `prompts:` still set loads and prints nothing
    (root / ".shiftlead.yml").write_text(
        "roles: {plain: {prompts: [{label: sweep, text: /stranded-work}, {label: ok, text: go}]}}\n"
    )
    assert cli.main(["roles"]) == 0 and "prompts" not in capsys.readouterr().out
    (root / ".shiftlead.yml").write_text("roles: {grinder: {grants: [fly]}}\n")
    assert cli.main(["roles"]) == 1 and "unknown grant 'fly'" in capsys.readouterr().err


def test_new_keep_mail_is_sent_only_when_asked(repo):
    """TD-075 step 4 (design §4.9b): `ao new --keep-mail` asks the host agent to keep the mail of
    the record the name held; without the flag the parameter is not sent at all, so an older host
    agent is never handed a keyword it would refuse."""
    _, calls = repo
    assert cli.main(["new", "seat", "--keep-mail"]) == 0
    assert created(calls)["keep_mail"] is True
    calls.clear()
    assert cli.main(["new", "seat2"]) == 0
    assert "keep_mail" not in created(calls)


def test_new_supervised_is_sent_only_when_asked(repo):
    """TD-103 slice (1), design §6: `ao new --supervised` marks the session as one to keep running;
    without the flag the parameter is not sent at all."""
    _, calls = repo
    assert cli.main(["new", "kept", "--supervised"]) == 0
    assert created(calls)["supervised"] is True
    calls.clear()
    assert cli.main(["new", "loose"]) == 0
    assert "supervised" not in created(calls)


def test_new_brief_is_a_supplement_to_the_role_and_refuses_prompt_beside_it(repo, capsys, monkeypatch):
    """Design §4.7, §4.8 (TD-114): `ao new --brief <path>` fills the `--role` template's *This repo's
    rules*, in place of the role's own; without a role the file is the whole brief; beside `--prompt`,
    which fills nothing, it is refused; and a whole brief given as one is said, and started."""
    root, calls = repo
    (root / "mine.md").write_text("repo rule for {lane}\n")
    assert cli.main(["new", "g1", "--role", "grinder", "--lane", "TD-1", "--brief", "mine.md"]) == 0
    prompt = created(calls)["prompt"]
    assert "## This repo's rules" in prompt and "repo rule for TD-1" in prompt and "**grinder**" in prompt

    calls.clear()
    assert cli.main(["new", "p1", "--brief", "mine.md"]) == 0
    assert created(calls)["prompt"] == "repo rule for (none given)\n"

    calls.clear()
    assert cli.main(["new", "g2", "--role", "grinder", "--brief", "mine.md", "--prompt", "hi"]) != 0
    assert "give one" in capsys.readouterr().err and not calls

    # relative to the repo the session starts in, not the shell's cwd
    elsewhere = root / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    calls.clear()
    assert cli.main(["new", "g4", "--dir", str(root), "--role", "grinder", "--brief", "mine.md"]) == 0
    assert "repo rule for free-pick" in created(calls)["prompt"]
    monkeypatch.chdir(root)

    (root / "whole.md").write_text("## Stop\n\nthe old copy\n")
    assert cli.main(["new", "g3", "--role", "grinder", "--brief", "whole.md"]) == 0
    assert "repeats the template's heading 'Stop'" in capsys.readouterr().err
