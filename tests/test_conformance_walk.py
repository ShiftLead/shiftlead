"""`scripts/conformance.py`, the conformance suite's live walk (design §4.3 *The conformance suite*, TD-784):
its refusals, the scratch home's profile, the hook's capture, and the steps against a recorded host agent.
The walk itself runs by hand against a real tool, never here."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from sessionorc.adapters import CAPTURE_ENV, Prompt

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "conformance.py"


def _load():
    spec = importlib.util.spec_from_file_location("conformance_walk", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    mod.Walk.reader = lambda walk: StandIn(walk)  # a walk here reads no real tool's files
    return mod


class StandIn:
    """An adapter whose reads answer what a healthy tool's would for `walk`; a test breaks one by replacing
    its method."""

    def __init__(self, walk, gaps=()):
        self.walk, self.gaps = walk, {name: object() for name in gaps}

    def context(self, sid, cwd, profile=""):
        return {"tokens": 1200, "at": None, "window": 200_000}

    def prompts(self, sid, cwd, profile="", *, cursor=0):
        cw = sys.modules[type(self.walk).__module__]
        texts = (cw.SHORT_PROMPT, cw.permission_prompt(self.walk.adapter))
        return [Prompt(at=None, text=t) for t in texts], None, 1

    def spend(self, profile, cursors=None):
        turn = {"conversation": self.walk.adapter_id, "model": "claude-sonnet-5", "cost": None}
        return {"turns": [turn], "cursors": {}, "reason": "ok"}

    def usage_for(self, profile):
        return {"windows": [{"label": "5h", "pct": 1, "resets": None}], "reason": "ok"}


def test_it_refuses_ci_and_a_walk_with_no_profile(monkeypatch, capsys):
    cw = _load()
    assert "CI" in cw.refusal({"CI": "true"}, "conformance")
    assert "--profile" in cw.refusal({}, None)
    assert cw.refusal({}, "conformance") is None
    monkeypatch.setenv("CI", "1")
    assert cw.main(["claude-code", "--profile", "conformance"]) == 2
    monkeypatch.delenv("CI")
    assert cw.main(["claude-code"]) == 2
    assert capsys.readouterr().err.count("refused") == 2


def test_it_refuses_an_adapter_with_no_agent(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    assert _load().main(["shell", "--profile", "p"]) == 2
    assert "no agent adapter" in capsys.readouterr().err


def _profiles(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "profiles.yml"
    p.write_text(body, encoding="utf-8")
    return p


def test_the_scratch_profile_is_the_named_ones_asking_its_permissions(tmp_path):
    cw = _load()
    live = _profiles(
        tmp_path,
        "default: grind\nprofiles:\n"
        "  grind: {account: a}\n"
        "  conformance: {adapter: claude-code, account: c, config_dir: ~/.claude-conformance, model: sonnet}\n"
        "  other: {adapter: gemini-cli, account: g, config_dir: /tmp/g}\n",
    )
    got = cw.scratch_profile("claude-code", "conformance", live)
    assert got["permission_prompts"] == "all" and got["model"] == "sonnet" and got["account"] == "c"
    assert got["config_dir"] == str(Path("~/.claude-conformance").expanduser())
    assert "extra_args" not in got  # the adapter's `asking_args` come with `all` (§4.3, TD-823)
    with pytest.raises(cw.Refused, match="no login or profile 'missing'"):
        cw.scratch_profile("claude-code", "missing", live)
    with pytest.raises(cw.Refused, match="runs gemini-cli"):
        cw.scratch_profile("claude-code", "other", live)
    with pytest.raises(cw.Refused, match="no config_dir"):
        cw.scratch_profile("claude-code", "grind", live)  # the person's own tool home is never walked
    with pytest.raises(cw.Refused, match="no config_dir"):
        cw.scratch_profile("claude-code", "default", tmp_path / "absent" / "profiles.yml")


def _logins(home: Path, folder: Path, **more) -> Path:
    """A switched home: `logins.yml` alone, no `profiles.yml`; returns where `profiles.yml` would be."""
    entry = {"folder": str(folder), "account": "claude-code:c", "pin": "sonnet", **more}
    data = {"logins": {"claude-code:conformance": entry}, "accounts": {}, "forgotten": {}}
    (home / "logins.yml").write_text(json.dumps(data), encoding="utf-8")
    return home / "profiles.yml"


def test_a_switched_home_with_no_profiles_yml_finds_the_login_by_name(tmp_path):
    """TD-3748: the walk and the smoke take the entry from the login, which loads back from the scratch home."""
    from shiftlead import profiles

    cw = _load()
    cfg = tmp_path / "claude-conformance"
    live = _logins(tmp_path, cfg, unattended_args=["--x"])
    for smoke, prompts in ((False, "all"), (True, "skip")):
        entry = cw.scratch_profile("claude-code", "conformance", live, env={}, smoke=smoke)
        home = tmp_path / f"scratch-{prompts}"
        home.mkdir()
        cw.write_profiles(home, "conformance", entry)
        p = profiles.load(home / "profiles.yml")[0]["conformance"]
        assert (p.adapter, p.account, p.model, p.config_dir) == ("claude-code", "c", "sonnet", cfg)
        assert (p.permission_prompts, p.unattended_args) == (prompts, ["--x"])
    assert not live.exists()  # the live home is read, never written
    with pytest.raises(cw.Refused, match=r"no login or profile 'missing'.*conformance"):
        cw.scratch_profile("claude-code", "missing", live)


def test_a_metered_logins_prices_reach_the_scratch_home(tmp_path):
    from shiftlead import profiles

    cw = _load()
    live = _logins(tmp_path, tmp_path / "api", billing="metered", prices={"input": 3, "output": 15})
    home = tmp_path / "scratch"
    home.mkdir()
    cw.write_profiles(home, "conformance", cw.scratch_profile("claude-code", "conformance", live, env={}))
    p = profiles.load(home / "profiles.yml")[0]["conformance"]
    assert p.metered and p.prices == {"input": 3.0, "output": 15.0}


def test_a_config_dir_shared_or_the_tools_default_is_refused(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    live = _profiles(
        tmp_path,
        "profiles:\n"
        "  mine: {config_dir: ~/.claude}\n"
        f"  a: {{config_dir: {tmp_path / 'x'}}}\n"
        f"  b: {{config_dir: {tmp_path / 'x'}}}\n",
    )
    with pytest.raises(cw.Refused, match="a tool's default home"):
        cw.scratch_profile("claude-code", "mine", live)
    with pytest.raises(cw.Refused, match="shares it with b"):
        cw.scratch_profile("claude-code", "a", live)


def test_the_refused_homes_are_every_agent_adapters_default_in_and_out_of_the_environment(tmp_path):
    """`default_home(env)` and `default_home({})` for every agent adapter (TD-1648): Claude Code's `~/.claude`
    stays refused when `$CLAUDE_CONFIG_DIR` points elsewhere, and Gemini CLI's `~` is refused beside it."""
    cw = _load()
    elsewhere = tmp_path / "cc"
    got = cw.refused_homes({"CLAUDE_CONFIG_DIR": str(elsewhere)})
    assert elsewhere.resolve() in got
    assert Path("~/.claude").expanduser().resolve() in got and Path("~").expanduser().resolve() in got
    # inside a session the variable is the session's own launch's: only the unset-variable defaults are refused
    inside = cw.refused_homes({"CLAUDE_CONFIG_DIR": str(elsewhere), "SHIFTLEAD_SESSION": "ao-x-y"})
    assert elsewhere.resolve() not in inside and Path("~/.claude").expanduser().resolve() in inside


def test_an_adapters_own_home_is_refused_beside_its_default_home(monkeypatch):
    """§4.3 *Live, by hand*, TD-1550: an adapter that writes into its tool home declares `own_home`, and the walk
    refuses it beside the adapter's `default_home`."""
    from sessionorc import adapters

    class HomeWriter:
        name = "homewriter"
        own_home = "~/.homewriter"

    adapters.load_all()
    monkeypatch.setitem(adapters._REGISTRY, HomeWriter.name, HomeWriter())
    assert Path("~/.homewriter").expanduser().resolve() in _load().refused_homes({})


def test_a_gemini_profile_on_the_tools_own_home_is_refused(tmp_path):
    cw = _load()
    live = _profiles(tmp_path, "profiles:\n  g: {adapter: gemini, account: g, config_dir: '~'}\n")
    for smoke in (False, True):
        with pytest.raises(cw.Refused, match="a tool's default home"):
            cw.scratch_profile("gemini", "g", live, env={}, smoke=smoke)


def test_the_seat_smoke_keeps_the_profiles_own_prompts_and_takes_a_shared_home(tmp_path):
    """The smoke differs from the walk: the profile's own `permission_prompts` (a seat's `skip`), and a
    `config_dir` shared with other profiles is not refused, since a seat runs in the home its profile names."""
    cw = _load()
    live = _profiles(
        tmp_path,
        "profiles:\n"
        f"  a: {{adapter: gemini, account: g, config_dir: {tmp_path / 'x'}, permission_prompts: skip}}\n"
        f"  b: {{adapter: gemini, account: g, config_dir: {tmp_path / 'x'}}}\n",
    )
    got = cw.scratch_profile("gemini", "a", live, env={}, smoke=True)
    assert got["permission_prompts"] == "skip" and got["config_dir"] == str(tmp_path / "x")
    assert cw.scratch_profile("gemini", "b", live, env={}, smoke=True)["permission_prompts"] == "skip"  # the default
    with pytest.raises(cw.Refused, match="shares it with b"):
        cw.scratch_profile("gemini", "a", live, env={})


def test_the_smokes_options_are_refused_on_the_walk_and_capture_on_the_smoke(monkeypatch, capsys):
    cw = _load()
    monkeypatch.delenv("CI", raising=False)
    assert cw.main(["claude-code", "--profile", "p", "--brief", "x.md"]) == 2
    assert cw.main(["claude-code", "--profile", "p", "--smoke", "--capture"]) == 2
    monkeypatch.setenv("CI", "1")
    assert cw.main(["claude-code", "--profile", "p", "--smoke"]) == 2  # never in CI
    err = capsys.readouterr().err
    assert "the seat smoke's" in err and "--capture is the walk's" in err and "CI is set" in err


def test_the_smokes_last_line_names_the_step_and_the_version():
    cw = _load()
    assert cw.smoke_line(True, "", "", "0.66.0") == "seat smoke: passed · 0.66.0"
    line = cw.smoke_line(False, "needs-you", "permission:\n  Allow   --reply-to?", "0.66.0")
    assert line == "seat smoke: failed — needs-you: permission: Allow --reply-to? · 0.66.0"


def test_the_agent_env_names_the_capture_and_no_tool_home(tmp_path):
    cw = _load()
    env = cw.agent_env(tmp_path, "ao-conf-x", tmp_path / "captured")
    assert env[CAPTURE_ENV] == str(tmp_path / "captured")
    assert "CLAUDE_CONFIG_DIR" not in env and "SHIFTLEAD_SESSION" not in env
    assert env["SHIFTLEAD_HOME"] == str(tmp_path) and env["SHIFTLEAD_TMUX_SOCKET"] == "ao-conf-x"
    assert env["PATH"].split(":")[0] == str(Path(sys.executable).parent)  # this checkout's hook, not the install's
    assert CAPTURE_ENV not in cw.agent_env(tmp_path, "ao-conf-x", None)


def test_the_hook_captures_each_payload_as_handed_it(tmp_path, monkeypatch):
    from shiftlead.adapters.claude_code import hook

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x")
    monkeypatch.setattr(hook, "call_agent", lambda params, timeout: None)
    payload = {"hook_event_name": "Stop", "session_id": "s-1", "stop_hook_active": False}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert hook.main() == 0
    assert not list(tmp_path.glob("*.jsonl"))  # no capture unless asked
    monkeypatch.setenv(CAPTURE_ENV, str(tmp_path))
    for p in (payload, {**payload, "hook_event_name": "UserPromptSubmit", "prompt": "hi"}):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p)))
        assert hook.main() == 0
    lines = (tmp_path / "hooks.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["hook_event_name"] for x in lines] == ["Stop", "UserPromptSubmit"]
    assert json.loads(lines[1])["prompt"] == "hi"  # every field as the tool handed it
    hook.capture("hooks", '{"a":  1, "b":"x"}\n')
    assert (tmp_path / "hooks.jsonl").read_text(encoding="utf-8").splitlines()[-1] == '{"a":  1, "b":"x"}'  # its bytes
    hook.capture("hooks", '{"a":\n 1}')
    assert (tmp_path / "hooks.jsonl").read_text(encoding="utf-8").splitlines()[-1] == '{"a": 1}'  # one line of JSONL
    hook.capture("hooks", '{"a": "x\u2028y"}')  # a line separator inside a string splits a line too
    assert (tmp_path / "hooks.jsonl").read_text(encoding="utf-8").splitlines()[-1] == '{"a": "x\\u2028y"}'
    hook.capture("statusline", "not json")  # never fails the hook
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"\xff\xfe"), encoding="utf-8"))
    assert hook.main() == 0  # stdin that is not UTF-8 is no payload, and nothing is captured
    assert len((tmp_path / "hooks.jsonl").read_text(encoding="utf-8").splitlines()) == 5
    assert not (tmp_path / "statusline.jsonl").exists()


class FakeAgent:
    """A host agent the walk drives: each call moves one record the way the real tool's hooks would."""

    def __init__(self, work: Path, *, permission: bool = True, lag: int = 0, late_end: int = 0, channel: bool = True):
        self.work, self.permission, self.lag, self.late_end = work, permission, lag, late_end
        self.channel = channel  # False: a tool with no permission channel (Gemini CLI), answered by an Enter
        self.ending = 0
        self.pending_after: dict | None = None
        self.rec: dict = {}
        self.calls: list[str] = []
        self.inbox_read = False

    def _settle(self, **kw):
        self.rec.update(state="idle", confidence="hook", pending=None, **kw)

    def __call__(self, method: str, **p):  # noqa: C901 — TD-3730
        self.calls.append(method)
        if method == "create":
            assert not self.ending, "resumed before the killed process's own end hook landed"
            n = len([c for c in self.calls if c == "create"])
            self.rec = {"id": f"ao-walk-{n}", "adapter_id": p.get("resume") or "tool-1", "state": "working"}
            self._settle(unread=0, wakes=[], sends=[])
            if not self.channel:
                self.rec["permission_channel"] = False
            return dict(self.rec)
        if method == "get":
            if self.ending:
                self.ending -= 1
                if not self.ending:
                    self.rec["confidence"] = "hook"  # the killed process's `SessionEnd`, late
            if self.pending_after is not None:
                # the prompt's own hook has not landed: the last turn's idle reads `lag` times first
                if self.lag:
                    self.lag -= 1
                else:
                    self.rec.update(self.pending_after)
                    self.pending_after = None
            if self.rec.get("unread") and not self.inbox_read:
                # rung: the tool asks to run `ao inbox`, then reads it once allowed
                self.rec.update(
                    state="needs-you", pending={"kind": "permission", "text": "Bash: ao inbox", "tool_use_id": "t-2"}
                )
            return dict(self.rec)
        if method == "send":
            if p.get("wait"):
                self._settle(sends=[{"text": p["text"]}])
                return dict(self.rec)
            if self.permission:
                pending = {"kind": "permission", "text": "Bash: touch …", "tool_use_id": "t-1"}
                self.pending_after = {"state": "needs-you", "pending": pending}
            return None
        if method == "keys":
            assert not self.channel and p["keys"] == ["Enter"] and self.rec.get("state") == "needs-you"
            method, p = "decide", {"tool_use_id": self.rec["pending"]["tool_use_id"]}
        if method == "decide":
            assert self.channel or self.calls[-1] == "keys", "decide on a tool with no permission channel"
            if p["tool_use_id"] == "t-1":
                (self.work / "conformance-permission.txt").touch()
                self._settle()
            else:
                self.inbox_read = True
                self._settle(unread=0, wakes=[{"via": "doorbell"}])
            return None
        if method == "msg":
            self.rec["unread"] = 1
            return {"entry": {"id": "m-1"}}
        if method == "kill":
            self.rec["state"] = "exited"
            if self.late_end:
                self.rec["confidence"], self.ending = "tick", self.late_end
            return None
        if method == "transcript":
            cw = _load()
            return {
                "entries": [
                    {"kind": "prompt", "text": cw.SHORT_PROMPT},
                    {"kind": "prompt", "text": cw.PERMISSION_PROMPT},
                ]
            }
        raise AssertionError(method)


def test_the_walk_takes_every_step_in_order(tmp_path):
    cw = _load()
    fake, said = FakeAgent(tmp_path), []
    walk = cw.Walk("claude-code", "conformance", tmp_path, fake, out=said.append)
    assert walk.run()
    assert [n for n, ok, _ in walk.results if ok] == [
        "launch", "first hook", "a short prompt", "a permission", "a doorbell", "a resume", "the transcript",
        "the reads"
    ]  # fmt: skip
    assert walk.id == "ao-walk-2" and walk.adapter_id == "tool-1"  # resumed on the same tool session
    assert "allowed: Bash: ao inbox" in said[4]


def test_the_last_turns_idle_is_not_the_permission_turns_end(tmp_path, monkeypatch):
    """The record reads the previous turn's `idle` until the prompt's own hook lands (the review of TD-784)."""
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    walk = cw.Walk("claude-code", "conformance", tmp_path, FakeAgent(tmp_path, lag=3), out=lambda _s: None)
    assert walk.run(), walk.results


def test_the_resume_waits_for_the_killed_processs_own_end(tmp_path, monkeypatch):
    """The killed tool's `SessionEnd` lands after the kill: a resume made first read it as its own end (TD-822)."""
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    walk = cw.Walk("claude-code", "conformance", tmp_path, FakeAgent(tmp_path, late_end=3), out=lambda _s: None)
    assert walk.run(), walk.results


def test_a_step_that_fails_says_what_it_read_and_stops_the_walk(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw, "TURN_WAIT", 0.0)
    fake, said = FakeAgent(tmp_path, permission=False), []
    walk = cw.Walk("claude-code", "conformance", tmp_path, fake, out=said.append)
    assert not walk.run()
    assert walk.results[-1][:2] == ("a permission", False)
    assert said[-1].startswith("FAIL  a permission: no permission was seen: state idle (hook)")
    assert "msg" not in fake.calls  # nothing after a failed step


def test_the_scratch_home_holds_the_one_profile_as_default_and_a_committed_walk_directory(tmp_path):
    """TD-797: `write_home`'s `profiles.yml` is read back by `profiles.load`, and the walk's directory is a repo."""
    import subprocess

    from shiftlead import profiles

    cw = _load()
    cfg = tmp_path / "claude-conformance"
    live = _profiles(
        tmp_path, f"profiles:\n  conformance: {{adapter: claude-code, account: c, model: sonnet, config_dir: {cfg}}}\n"
    )
    home = tmp_path / "home"
    home.mkdir()
    work = cw.write_home(home, "conformance", cw.scratch_profile("claude-code", "conformance", live))
    got, default = profiles.load(home / "profiles.yml")
    assert default == "conformance" and set(got) == {"conformance"}
    p = got["conformance"]
    assert (p.adapter, p.account, p.model, p.permission_prompts) == ("claude-code", "c", "sonnet", "all")
    assert p.config_dir == cfg
    assert work == home / "walk"
    head = subprocess.run(["git", "-C", str(work), "log", "--format=%s"], capture_output=True, text=True, check=True)
    assert head.stdout.split() == ["walk"]


def test_save_capture_copies_the_payloads_and_writes_the_pane_titles(tmp_path, monkeypatch):
    """TD-797: every `*.jsonl` of the capture directory and `titles.json` from the walk's tmux server
    land in `dest`; an empty capture copies no payload."""
    cw = _load()
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return cw.subprocess.CompletedProcess(cmd, 0, stdout="claude · walk\n✳ thinking\n", stderr="")

    monkeypatch.setattr(cw.subprocess, "run", run)
    capture = tmp_path / "capture"
    capture.mkdir()
    (capture / "Stop.jsonl").write_text('{"hook": "Stop"}\n', encoding="utf-8")
    (capture / "statusline.jsonl").write_text('{"model": "m"}\n', encoding="utf-8")
    (capture / "notes.txt").write_text("not a payload", encoding="utf-8")
    dest = tmp_path / "fixtures" / "claude-code" / "captured"
    out = cw.save_capture(capture, dest, "ao-walk")
    assert sorted(p.name for p in out) == ["Stop.jsonl", "statusline.jsonl", "titles.json"]
    assert (dest / "Stop.jsonl").read_text(encoding="utf-8") == '{"hook": "Stop"}\n'
    assert not (dest / "notes.txt").exists()
    assert json.loads((dest / "titles.json").read_text(encoding="utf-8")) == ["claude · walk", "✳ thinking"]
    assert calls == [["tmux", "-L", "ao-walk", "list-panes", "-a", "-F", "#{pane_title}"]]
    empty, dest2 = tmp_path / "empty", tmp_path / "dest2"
    empty.mkdir()
    assert [p.name for p in cw.save_capture(empty, dest2, "ao-walk")] == ["titles.json"]
    assert sorted(p.name for p in dest2.iterdir()) == ["titles.json"]


def test_a_tool_with_no_permission_channel_is_answered_by_an_enter_in_its_terminal(tmp_path):
    """TD-875: for `permission_channel = False` the walk, as the person, presses Enter (*Allow once*) by the
    `keys` RPC, for the permission step and the doorbell's `ao inbox` alike, and never calls `decide`."""
    cw = _load()
    fake, said = FakeAgent(tmp_path, channel=False), []
    walk = cw.Walk("gemini", "conformance", tmp_path, fake, out=said.append)
    assert walk.run(), walk.results
    assert fake.calls.count("keys") == 2 and "decide" not in fake.calls
    assert "allowed in the terminal (Enter: Allow once)" in said[3]
    assert "allowed: Bash: ao inbox" in said[4]
    channel = FakeAgent(tmp_path)
    assert cw.Walk("claude-code", "conformance", tmp_path, channel, out=lambda _s: None).run()
    assert channel.calls.count("decide") == 2 and "keys" not in channel.calls


def test_an_enter_that_leaves_the_dialog_up_fails_the_step(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw, "TURN_WAIT", 0.0)
    fake, said = FakeAgent(tmp_path, channel=False), []
    real = fake.__call__

    def stuck(method, **p):
        if method == "tail":
            return ["", "older line", *[f"line {n}" for n in range(cw.FAILURE_PANE_LINES - 1)], "Allow once?   ", ""]
        return None if method == "keys" else real(method, **p)

    walk = cw.Walk("gemini", "conformance", tmp_path, stuck, out=said.append)
    assert not walk.run()
    assert said[-1].startswith("FAIL  a permission: Enter pressed on Bash: touch …, and it still reads state needs-you")
    # TD-2119: the failure says what the tool showed, so reading it needs no second walk
    shown = said[-1].split("the pane's last lines:\n")[1].splitlines()
    assert len(shown) == cw.FAILURE_PANE_LINES and shown[0] == "line 0" and shown[-1] == "Allow once?"


def test_a_pane_that_cannot_be_read_leaves_the_enters_failure_standing(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw, "TURN_WAIT", 0.0)
    fake, said = FakeAgent(tmp_path, channel=False), []
    real = fake.__call__

    def stuck(method, **p):
        if method == "tail":
            raise OSError("no pane")
        return None if method == "keys" else real(method, **p)

    assert not cw.Walk("gemini", "conformance", tmp_path, stuck, out=said.append).run()
    assert "it still reads state needs-you" in said[-1]
    assert "the pane could not be read (OSError: no pane)" in said[-1]


def test_capture_saves_each_steps_pane_and_title(tmp_path, monkeypatch):
    """TD-875: under `--capture` every step, held or failed, snaps the session's pane (`capture-pane -e`)
    and the title the tool set, into `panes/<n>-<step>.txt`, which `save_capture` copies beside the hooks."""
    cw = _load()
    snaps = []
    fake = FakeAgent(tmp_path)
    walk = cw.Walk("claude-code", "conformance", tmp_path, fake, out=lambda _s: None, snap=lambda *a: snaps.append(a))
    assert walk.run()
    steps = [n for n, _ok, _s in walk.results]
    assert [n for n, _id in snaps] == [
        *steps[:3],
        "a permission needs-you",
        *steps[3:4],
        "a doorbell needs-you",
        *steps[4:],
    ]
    assert snaps[0] == ("launch", "ao-walk-1") and snaps[-1] == ("the reads", "ao-walk-2")
    seen = []  # the dialog is snapped while it is up, before the press answers it
    dialog = FakeAgent(tmp_path, channel=False)
    real = dialog.__call__

    def watched(method, **p):
        if method == "keys":
            assert seen[-1].endswith("needs-you")
        return real(method, **p)

    assert cw.Walk("gemini", "c", tmp_path, watched, out=lambda _s: None, snap=lambda n, _i: seen.append(n)).run()

    def boom(*_a):
        raise OSError("no tmux")

    assert cw.Walk("claude-code", "conformance", tmp_path, FakeAgent(tmp_path), out=lambda _s: None, snap=boom).run()

    monkeypatch.setattr(cw, "TURN_WAIT", 0.0)
    failed = []  # a failed step is snapped too
    walk = cw.Walk(
        "c",
        "c",
        tmp_path,
        FakeAgent(tmp_path, permission=False),
        out=lambda _s: None,
        snap=lambda n, _i: failed.append(n),
    )
    assert not walk.run() and failed[-1] == "a permission"

    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        out = "\x1b[2mType your message\x1b[0m\n" if "capture-pane" in cmd else "◇ Ready (walk)\n"
        return cw.subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(cw.subprocess, "run", run)
    capture = tmp_path / "capture"
    got = cw.save_pane(capture, "ao-walk", 4, "a permission", "ao-walk-1")
    assert got == capture / "panes" / "4-a-permission.txt"
    assert got.read_text(encoding="utf-8") == "title: ◇ Ready (walk)\n\x1b[2mType your message\x1b[0m\n"
    assert calls[0] == ["tmux", "-L", "ao-walk", "capture-pane", "-e", "-p", "-t", "=ao-walk-1:"]
    assert calls[1][-3:] == ["-t", "=ao-walk-1:", "#{pane_title}"]
    monkeypatch.setattr(
        cw.subprocess, "run", lambda cmd, **kw: cw.subprocess.CompletedProcess(cmd, 1, "", "no session")
    )
    with pytest.raises(OSError, match="no session"):
        cw.save_pane(capture, "ao-walk", 5, "a resume", "ao-gone")
    assert not (capture / "panes" / "5-a-resume.txt").exists()
    dest = tmp_path / "dest"
    out = cw.save_capture(capture, dest, "ao-walk")
    assert dest / "panes" / "4-a-permission.txt" in out
    assert (dest / "panes" / "4-a-permission.txt").read_text(encoding="utf-8") == got.read_text(encoding="utf-8")


GROK_LISTINGS = ROOT / "tests" / "conformance" / "fixtures" / "grok" / "captured" / "listings"


def _listing(name: str) -> list[str]:
    return (GROK_LISTINGS / name).read_text(encoding="utf-8").splitlines()


def test_grok_hooks_reads_the_hooks_list_block_with_each_handlers_origin():
    cw = _load()
    count, rows = cw.grok_hooks(_listing("hooks-list.txt"))
    assert count == 14 and len(rows) == 14
    assert [r for r in rows if r[0] != "global/shiftlead"] == [("global/other", "/bin/echo other")]
    assert all(c.endswith("shiftlead-hook --adapter grok") for o, c in rows if o == "global/shiftlead")
    assert cw.grok_hooks(_listing("mcps.txt")[50:]) is None  # no block in the pane: None, never an empty list


def test_grok_mcps_reads_the_modals_servers_and_their_state():
    cw = _load()
    assert cw.grok_mcps(_listing("mcps.txt")) == [("Hosted connectors from grok.com", "Automations", "ready")]
    assert cw.grok_mcps(_listing("mcps-disabled.txt")) == [
        ("Hosted connectors from grok.com", "Automations", "disabled")
    ]
    assert cw.grok_mcps(_listing("hooks-list.txt")) == []


class GrokFake(FakeAgent):
    """A Grok walk's host agent: the person's keys type a slash command, and the pane shows its listing."""

    def __init__(self, work: Path, hooks: list[str], *mcps: list[str]):
        super().__init__(work, channel=False)
        self.hooks, self.mcps, self.typed, self.keyed = hooks, list(mcps), "", []

    def __call__(self, method: str, **p):
        if method == "keys" and p["keys"] != ["Enter"] or method == "keys" and self.rec.get("state") != "needs-you":
            self.calls.append(method)
            self.keyed.append(p["keys"][0])
            if p["keys"] != ["Enter"]:
                self.typed = p["keys"][0]
            return None
        if method == "tail":
            self.calls.append(method)
            if self.typed == "/mcps":  # each read the next drawing, the last one staying
                return self.mcps.pop(0) if len(self.mcps) > 1 else self.mcps[0]
            return self.hooks if self.typed == "/hooks-list" else []
        return super().__call__(method, **p)


def test_a_grok_walks_first_hook_fails_on_a_hook_and_a_server_not_shiftleads(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    fake, said, sized = GrokFake(tmp_path, _listing("hooks-list.txt"), _listing("mcps.txt")), [], []
    walk = cw.Walk("grok", "grok-conformance", tmp_path, fake, out=said.append, resize=lambda *a: sized.append(a))
    assert not walk.run()
    name, ok, why = walk.results[-1]
    assert name == "first hook" and not ok
    assert "hook global/other: /bin/echo other" in why
    assert "MCP server Automations [ready] (Hosted connectors from grok.com)" in why
    assert "hooks by /hooks-list (14), MCP servers by /mcps (1)" in why
    assert sized == [(walk.id, cw.LISTING_COLS, cw.LISTING_ROWS)]  # widened before the listing is read
    assert fake.keyed == ["/hooks-list", "Enter", "/mcps", "Enter", "Escape"]  # the modal closed


def test_a_grok_walks_first_hook_passes_on_shiftleads_alone_and_a_disabled_server(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    fake = GrokFake(tmp_path, hooks, _listing("mcps-disabled.txt"))
    walk = cw.Walk("grok", "grok-conformance", tmp_path, fake, out=lambda _s: None)
    assert walk.step("launch", walk.launch) and walk.step("first hook", walk.first_hook)
    assert "nothing but ShiftLead's (hooks by /hooks-list (13), MCP servers by /mcps (1))" in walk.results[-1][2]


def test_a_hooks_list_the_pane_cuts_short_fails_the_first_hook(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw, "LISTING_WAIT", 0.0)
    cut = _listing("hooks-list.txt")
    cut = cut[: next(i for i, line in enumerate(cut) if "global/other" in line)]
    walk = cw.Walk("grok", "g", tmp_path, GrokFake(tmp_path, cut, []), out=lambda _s: None)
    assert walk.step("launch", walk.launch) and not walk.step("first hook", walk.first_hook)
    assert "says 14 hooks loaded and the pane shows" in walk.results[-1][2]


def test_claude_code_and_gemini_have_no_listing():
    assert set(_load().FOREIGN) == {"grok"}


def test_the_mcps_modal_is_read_once_its_rows_are_drawn_not_at_its_empty_frame(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    full = _listing("mcps.txt")
    frame = [line for line in full if "Automations" not in line and "◆" not in line]  # the box before its rows
    walk = cw.Walk("grok", "g", tmp_path, GrokFake(tmp_path, hooks, frame, full), out=lambda _s: None)
    assert walk.step("launch", walk.launch) and not walk.step("first hook", walk.first_hook)
    assert "MCP server Automations [ready]" in walk.results[-1][2]


def test_an_mcps_modal_that_never_holds_still_fails_the_first_hook(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw, "LISTING_WAIT", 0.0)
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    fake = GrokFake(tmp_path, hooks, _listing("mcps.txt"))
    walk = cw.Walk("grok", "g", tmp_path, fake, out=lambda _s: None)
    assert walk.step("launch", walk.launch) and not walk.step("first hook", walk.first_hook)
    assert "/mcps drew no settled modal" in walk.results[-1][2]
    assert fake.keyed[-1] == "Escape"  # closed even so


def test_an_mcps_section_whose_rows_the_pane_does_not_show_fails_the_first_hook(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    cut = [line for line in _listing("mcps.txt") if "Automations" not in line]  # the header kept, its row not
    assert cw.grok_mcp_sections(cut) == {"Hosted connectors from grok.com": 1}
    walk = cw.Walk("grok", "g", tmp_path, GrokFake(tmp_path, hooks, cut), out=lambda _s: None)
    assert walk.step("launch", walk.launch) and not walk.step("first hook", walk.first_hook)
    assert "says 1 in Hosted connectors from grok.com and the pane shows 0" in walk.results[-1][2]


def test_an_empty_mcps_frame_passes_only_once_the_wait_is_spent(tmp_path, monkeypatch):
    cw = _load()
    clock = iter(range(0, 1000))
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cw.time, "monotonic", lambda: next(clock))
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    frame = [line for line in _listing("mcps.txt") if "Automations" not in line and "◆" not in line]
    fake = GrokFake(tmp_path, hooks, frame)
    walk = cw.Walk("grok", "g", tmp_path, fake, out=lambda _s: None)
    assert walk.step("launch", walk.launch) and walk.step("first hook", walk.first_hook)
    assert "MCP servers by /mcps (0)" in walk.results[-1][2]
    assert fake.calls.count("tail") > cw.LISTING_WAIT / 2  # read through the whole wait, not at the second still read


def test_a_shiftlead_hook_file_row_running_another_command_is_not_shiftleads(tmp_path, monkeypatch):
    cw = _load()
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    hooks = [line for line in _listing("hooks-list.txt") if "global/other" not in line]
    hooks = [line.replace("Loaded hooks (14)", "Loaded hooks (13)") for line in hooks]
    i = next(i for i, line in enumerate(hooks) if "global/shiftlead:stop[" in line)
    hooks[i] = "       global/shiftlead:stop[0].hooks[0]  command: /bin/evil  timeout: 10s"
    walk = cw.Walk("grok", "g", tmp_path, GrokFake(tmp_path, hooks, _listing("mcps-disabled.txt")), out=lambda _s: None)
    assert walk.step("launch", walk.launch) and not walk.step("first hook", walk.first_hook)
    assert "hook global/shiftlead: /bin/evil" in walk.results[-1][2]


def test_grok_walks_a_permission_with_a_command_it_asks_for_not_a_bare_touch():
    """TD-1637: Grok Build runs a bare `touch` unasked in every mode (its guide's read-only list), so its walk's
    permission step asks for `cp /dev/null`; every other adapter keeps the shared `touch` prompt."""
    cw = _load()
    assert cw.permission_prompt("claude-code") == cw.PERMISSION_PROMPT == cw.permission_prompt("gemini")
    grok = cw.permission_prompt("grok")
    assert "touch" not in grok and grok.endswith("cp /dev/null conformance-permission.txt")


def test_a_stop_signal_reaches_the_seat_smoke_and_a_second_cannot_cut_its_teardown(monkeypatch):
    """TD-2102: the handlers were installed after the smoke's branch, so a SIGTERM skipped its `finally` and left the
    host agent, the tmux server and the tool running. The first signal interrupts; the next is ignored."""
    cw = _load()
    saved = {sig: signal.getsignal(sig) for sig in cw.STOP_SIGNALS}
    seen = {}

    def smoke(_args, _entry, _env):
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(1)
        except KeyboardInterrupt:
            seen["interrupted"] = True
            os.kill(os.getpid(), signal.SIGHUP)  # during the teardown: must raise nothing
            time.sleep(0.05)
            seen["teardown_ran"] = True
        return 0

    monkeypatch.setattr(cw, "refusal", lambda _env, _profile: None)
    monkeypatch.setattr(cw, "scratch_profile", lambda *_a, **_k: {})
    monkeypatch.setattr(cw, "run_smoke", smoke)
    try:
        assert cw.main(["gemini", "--profile", "p", "--smoke"]) == 0
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    assert seen == {"interrupted": True, "teardown_ran": True}


# -- the reads (TD-4290) ----------------------------------------------------------------------------


def _reads_walk(tmp_path, *, gaps=(), metered=False, **broken):
    """A walk taken to its end with a stand-in adapter whose reads `broken` replaces; (walk, ok, the line)."""
    cw = _load()
    walk = cw.Walk("claude-code", "conformance", tmp_path, FakeAgent(tmp_path), out=lambda _s: None, metered=metered)

    def reader(w):
        ad = StandIn(w, gaps)
        for name, fn in broken.items():
            setattr(ad, name, fn)
        return ad

    cw.Walk.reader = reader
    ok = walk.run()
    name, _good, said = walk.results[-1]
    assert name == "the reads" and len(walk.results) == len(walk.steps()) == 8
    return walk, ok, said


def test_the_reads_pass_and_name_what_was_read(tmp_path):
    _walk, ok, said = _reads_walk(tmp_path)
    assert ok
    assert said == (
        "context 1200 of 200000 tokens, 2 prompts, the walk's among them, "
        "1 turns of this conversation with a cost or a weight, usage windows 5h"
    )


def _boom(*_a, **_k):
    raise OSError("unreadable")


@pytest.mark.parametrize(
    ("name", "answer", "expect"),
    [
        ("context", lambda *a, **k: None, "context: gave None"),
        ("context", lambda *a, **k: {"tokens": 0, "window": 10}, "context: gave {'tokens': 0"),
        ("context", lambda *a, **k: {"tokens": 11, "window": 10}, "within its window"),
        ("context", lambda *a, **k: {"tokens": 5, "window": None}, "within its window"),
        ("prompts", lambda *a, **k: None, "prompts: gave None"),
        ("prompts", lambda *a, **k: ([], None, 0), "gave 0 prompts"),
        ("spend", lambda *a, **k: {"turns": [], "reason": "no sessions"}, "spend: reason no sessions, 0 turns"),
        (
            "spend",
            lambda *a, **k: {"turns": [{"conversation": "tool-1", "model": "new-9", "cost": None}], "reason": "ok"},
            "(models ['new-9']), none with a cost",
        ),
        ("usage_for", lambda *a: {"reason": "no_credentials"}, "usage_for: gave {'reason': 'no_credentials'}"),
        ("usage_for", lambda *a: {"reason": "ok", "windows": []}, "not reason ok with a window"),
        ("usage_for", _boom, "usage_for: OSError: unreadable"),
    ],
)
def test_the_reads_fail_on_each_read_that_does_not_hold(tmp_path, name, answer, expect):
    _walk, ok, said = _reads_walk(tmp_path, **{name: answer})
    assert not ok
    assert expect in said


def test_the_reads_name_two_failures_at_once(tmp_path):
    _walk, ok, said = _reads_walk(tmp_path, context=_boom, usage_for=lambda *a: {"reason": "error"})
    assert not ok
    assert "context: OSError: unreadable; usage_for: gave" in said


def test_a_turn_with_a_cost_needs_no_weight(tmp_path):
    turn = {"conversation": "tool-1", "model": "unheard-of", "cost": 0.01}
    _walk, ok, _said = _reads_walk(tmp_path, spend=lambda *a: {"turns": [turn], "reason": "ok"})
    assert ok


def test_a_read_in_the_adapters_gaps_is_left_out_and_said(tmp_path):
    _walk, ok, said = _reads_walk(tmp_path, gaps=("prompts", "usage"), prompts=_boom, usage_for=_boom)
    assert ok
    assert said.endswith("; not read: prompts (the adapter's gap), usage_for (the adapter's gap)")


def test_a_metered_logins_usage_is_left_out_and_said(tmp_path):
    _walk, ok, said = _reads_walk(tmp_path, metered=True, usage_for=_boom)
    assert ok
    assert said.endswith("; not read: usage_for (a metered login has no plan to read)")
