"""Claude Code's Console sign-in kept in its own login's folder (design §4.2b *What the adapter reads*, TD-3821)."""

import json
from pathlib import Path

import pytest

from sessionorc import adapters, logins, teamstore, tools
from shiftlead import profiles
from shiftlead.adapters.claude_code import ClaudeCodeAdapter, global_config_file, pretrust


def _signed(folder: Path, org: str, billing: str, **more) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    account = {"accountUuid": "u-1", "organizationUuid": org, "displayName": "Ada", "billingType": billing}
    (folder / ".claude.json").write_text(json.dumps({"oauthAccount": account, **more}), encoding="utf-8")
    return folder


def _console(folder: Path, name: str = "default", **cred) -> None:
    (folder / "anthropic" / "credentials").mkdir(parents=True, exist_ok=True)
    (folder / "anthropic" / "active_config").write_text(name, encoding="utf-8")
    doc = {"access_token": "t", "refresh_token": "r", "expires_at": 1, **cred}
    (folder / "anthropic" / "credentials" / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_a_folder_sets_both_variables_and_the_default_home_neither(tmp_path):
    ad = ClaudeCodeAdapter()
    d = tmp_path / "c"
    assert ad.home_env(d) == {"CLAUDE_CONFIG_DIR": str(d), "ANTHROPIC_CONFIG_DIR": str(d / "anthropic")}
    assert ad.home_env(Path("~/.claude")) == {}


def test_a_launch_sets_what_the_tools_shell_sets(tmp_path, monkeypatch):
    ad = ClaudeCodeAdapter()
    d = tmp_path / "c"
    monkeypatch.setattr(profiles, "get", lambda name: profiles.Profile(name="c", config_dir=d))
    spec = ad.launch(profile="c", resume=None, prompt=None, unattended=False, cwd=tmp_path)
    assert {k: spec.env.get(k) for k in ad.home_env(d)} == ad.home_env(d)
    monkeypatch.setattr(profiles, "get", lambda name: profiles.Profile(name="default"))
    spec = ad.launch(profile="", resume=None, prompt=None, unattended=False, cwd=tmp_path)
    assert "ANTHROPIC_CONFIG_DIR" not in spec.env
    named = profiles.Profile(name="d", config_dir=Path("~/.claude").expanduser())  # the default home, by its path
    monkeypatch.setattr(profiles, "get", lambda name: named)
    spec = ad.launch(profile="d", resume=None, prompt=None, unattended=False, cwd=tmp_path)
    assert "CLAUDE_CONFIG_DIR" in spec.env and "ANTHROPIC_CONFIG_DIR" not in spec.env


def test_one_person_in_two_organizations_is_two_accounts(tmp_path):
    ad = ClaudeCodeAdapter()
    plan = ad.identity(_signed(tmp_path / "a", "o-1", "stripe_subscription"), b"s")
    again = ad.identity(_signed(tmp_path / "b", "o-1", "stripe_subscription"), b"s")
    console = ad.identity(_signed(tmp_path / "c", "o-2", "prepaid"), b"s")
    assert plan["match"] == again["match"] != console["match"]
    assert (plan["billing"], console["billing"]) == ("subscription", "metered")


def test_a_console_sign_in_reads_from_its_own_folder(tmp_path):
    ad = ClaudeCodeAdapter()
    (tmp_path / "new").mkdir()
    assert ad.credentials_ok(tmp_path / "new") is None  # no sign-in recorded: nothing is missing
    d = _signed(tmp_path / "c", "o-2", "prepaid")
    assert ad.credentials_ok(d) is False  # recorded here, kept elsewhere: a launch has nothing to sign in with
    (d / ".credentials.json").write_text("{}", encoding="utf-8")
    assert ad.credentials_ok(d) is False
    _console(d, "work")
    assert ad.credentials_ok(d) is True  # its access token is past, its refresh token carries on
    _console(d, "work", refresh_token=None)
    assert ad.credentials_ok(d) is False


def test_a_console_sign_in_that_made_a_key_is_not_called_missing(tmp_path):
    ad = ClaudeCodeAdapter()
    assert ad.credentials_ok(_signed(tmp_path / "k", "o-2", "prepaid", primaryApiKey="sk")) is None
    d = _signed(tmp_path / "f", "o-2", "prepaid")
    (d / ".credentials.json").write_text(json.dumps({"someKey": "sk"}), encoding="utf-8")
    assert ad.credentials_ok(d) is None
    (d / ".credentials.json").write_text(json.dumps({"mcpOAuth": {"x": {}}}), encoding="utf-8")
    assert ad.credentials_ok(d) is False  # another service's sign-in is not the login's
    # the default home's Console sign-in is rightly kept in Anthropic's own folder
    home = Path("~/.claude").expanduser()
    home.mkdir(parents=True)
    account = {"accountUuid": "u", "billingType": "prepaid"}
    Path("~/.claude.json").expanduser().write_text(json.dumps({"oauthAccount": account}), encoding="utf-8")
    assert ad.credentials_ok(home) is None


def test_a_key_a_launch_would_run_on_is_not_a_missing_sign_in(tmp_path, monkeypatch):
    ad = ClaudeCodeAdapter()
    d = _signed(tmp_path / "h", "o-2", "prepaid")
    assert ad.credentials_ok(d) is False
    (d / "settings.json").write_text(json.dumps({"apiKeyHelper": "echo k"}), encoding="utf-8")
    assert ad.credentials_ok(d) is None
    (d / "settings.json").unlink()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-host")
    assert ad.credentials_ok(d) is None


def test_doctor_reads_a_console_sign_in_as_something_to_run_on(tmp_path):
    ad = ClaudeCodeAdapter()
    d = _signed(tmp_path / "c", "o-2", "prepaid")
    prof = profiles.Profile(name="c", config_dir=d, billing="metered")
    assert ad._key_set(prof) is False
    _console(d)
    assert ad._key_set(prof) is True
    made = profiles.Profile(name="k", config_dir=_signed(tmp_path / "k", "o-2", "prepaid", primaryApiKey="sk"))
    assert ad._key_set(made) is True


def test_a_launch_marks_the_first_run_done_only_where_a_sign_in_is_recorded(tmp_path):
    d = _signed(tmp_path / "c", "o-2", "prepaid")
    prof = profiles.Profile(name="c", config_dir=d)
    assert pretrust(tmp_path, prof) is True
    assert json.loads(global_config_file(prof).read_text())["hasCompletedOnboarding"] is True
    assert pretrust(tmp_path, prof) is False
    bare = profiles.Profile(name="b", config_dir=tmp_path / "b")
    pretrust(tmp_path, bare)
    assert "hasCompletedOnboarding" not in json.loads(global_config_file(bare).read_text())


def _read(tmp_path, monkeypatch, *names):
    ad = adapters.get("claude-code")
    monkeypatch.setattr(adapters, "names", lambda: ["claude-code"])
    monkeypatch.setattr(adapters, "known_tools", lambda: [])
    monkeypatch.setattr(ad, "find", lambda: "/bin/claude")
    monkeypatch.setattr(ad, "tool_version", lambda env: "2.0.0 (Claude Code)")
    data = logins.empty()
    for name, account in names:
        data["logins"][f"claude-code:{name}"] = {"folder": str(tmp_path / name), "account": f"claude-code:{account}"}
    logins.save(data, "fixture", tmp_path)
    return tools.read(b"s" * 32, env={}, home=tmp_path, memory=logins.Memory())


def test_a_plan_and_a_console_account_carry_no_mark_and_a_real_mismatch_launches_nothing(tmp_path, monkeypatch):
    _signed(tmp_path / "main", "o-1", "stripe_subscription")
    _signed(tmp_path / "spare", "o-1", "stripe_subscription")
    _console(_signed(tmp_path / "console", "o-2", "prepaid"))
    names = [("main", "paul"), ("spare", "paul"), ("console", "console")]
    rows = teamstore.login_rows(_read(tmp_path, monkeypatch, *names), {})
    assert [r["mismatch"] for r in rows.values()] == [False] * 3
    assert {teamstore.unusable(r) for r in rows.values()} == {None}
    # signed in as another organization under the account's name: both of its logins are passed over
    _signed(tmp_path / "spare", "o-3", "stripe_subscription")
    rows = teamstore.login_rows(_read(tmp_path, monkeypatch, *names), {})
    why = "its account's logins read different accounts"
    assert {k: teamstore.unusable(r) for k, r in rows.items()} == {
        "claude-code:main": why,
        "claude-code:spare": why,
        "claude-code:console": None,
    }
