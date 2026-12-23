"""Gemini CLI's start context, mail and the repo's start hooks (design §4.3 *The second adapter: Gemini CLI*,
TD-786 slice 2): `SessionStart` hands the tool the launch's start-context file and what the main checkout's
cadence runner printed as `additionalContext`, read before it reports; `BeforeAgent` hands it the unread line
the `hook` RPC counted, never at the doorbell's own prompt."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_gemini_adapter import home  # noqa: F401 — the fixture: a scratch home, the layer installed

from sessionorc import adapters, mail
from sessionorc.agent import HostAgent
from sessionorc.client import LocalClient
from shiftlead.adapters import gemini
from shiftlead.adapters.gemini import GeminiAdapter, hook


def _run(monkeypatch, capsys, payload: dict, reply=None) -> tuple[list[dict], dict | None]:
    sent: list[dict] = []
    monkeypatch.setattr(hook, "call_agent", lambda params, timeout: sent.append(dict(params)) or reply)
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-g")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert hook.main() == 0
    out = capsys.readouterr().out
    return sent, (json.loads(out) if out else None)


def test_the_start_hook_outlasts_the_runner_and_the_rest_stay_short():
    layer = gemini.layer_settings("/v/bin/shiftlead-hook")["hooks"]
    start = layer["SessionStart"][0]["hooks"][0]["timeout"]
    assert start >= (hook.START_HOOKS_TIMEOUT + 10 + 3) * 1000  # the runner, its `git` read, the report
    assert {ev: h[0]["hooks"][0]["timeout"] for ev, h in layer.items() if ev != "SessionStart"} == {
        ev: gemini.HOOK_TIMEOUT_MS for ev in gemini.HOOK_EVENTS if ev != "SessionStart"
    }


def test_a_launch_names_its_start_context_file_never_the_text(home):  # noqa: F811
    ad = GeminiAdapter(binary="/opt/gemini")
    assert ad.start_context is True
    _older_layer()  # the hook's road: under a layer that takes no brief
    spec = ad.launch(
        profile="", resume=None, prompt=None, unattended=True, cwd=home, start_context="PREFACE\n\nbe brief"
    )
    f = Path(spec.env[hook.START_CONTEXT_ENV])
    assert f.read_text() == "PREFACE\n\nbe brief" and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert not any("be brief" in a for a in spec.argv)  # no prose in the argv (§4.1)
    again = ad.launch(profile="", resume=spec.adapter_id, prompt=None, unattended=True, cwd=home, start_context="X")
    assert again.env[hook.START_CONTEXT_ENV] == str(f) and f.read_text() == "X"  # a resume is handed it again
    bare = ad.launch(profile="", resume=None, prompt=None, unattended=True, cwd=home)
    assert hook.START_CONTEXT_ENV not in bare.env


def _repo_with_runner(tmp_path: Path, script: str, executable: bool = True) -> tuple[Path, Path]:
    """A main checkout whose `scripts/cadence_hooks.sh` runs `script`, and a worktree of it with none."""
    main = tmp_path / "repo"
    (main / "scripts").mkdir(parents=True)
    runner = main / "scripts" / "cadence_hooks.sh"
    runner.write_text(f"#!/bin/sh\n{script}\n")
    runner.chmod(0o755 if executable else 0o644)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    wt = tmp_path / "wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    (wt / "scripts" / "cadence_hooks.sh").unlink(missing_ok=True)  # untracked: the worktree has no copy
    return main, wt


def test_session_start_hands_the_start_context_and_the_main_checkouts_runner_before_it_reports(
    tmp_path, monkeypatch, capsys
):
    main, wt = _repo_with_runner(tmp_path, f'echo "due: TD-1 ($1)"; pwd > {tmp_path / "ran"}')
    told = tmp_path / "ctx"
    told.write_text("PREFACE\n\nthe brief's start\n")
    monkeypatch.setenv(hook.START_CONTEXT_ENV, str(told))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(wt))
    payload = {"hook_event_name": "SessionStart", "source": "startup", "session_id": "s1", "cwd": str(wt)}
    ran_at_report: list[bool] = []
    monkeypatch.setattr(
        hook, "report", lambda params, session: ran_at_report.append((tmp_path / "ran").exists()) or sent.append(params)
    )
    sent: list[dict] = []
    _, out = _run(monkeypatch, capsys, payload)
    assert out == {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "PREFACE\n\nthe brief's start\n\ndue: TD-1 (--session-start)",
        }
    }
    assert ran_at_report == [True] and sent[0]["state"] == "idle" and "mail" not in sent[0]  # run, then reported
    assert (tmp_path / "ran").read_text().strip() == str(wt)  # in the session's directory, as the tool's line runs
    # a resume and a `/clear` are handed it again
    for source in ("resume", "clear"):
        _, again = _run(monkeypatch, capsys, {**payload, "source": source})
        assert again == out


@pytest.mark.parametrize("case", ["not-executable", "no-repo", "fails"])
def test_no_runner_to_run_hands_the_start_context_alone(tmp_path, monkeypatch, capsys, case):
    if case == "no-repo":
        wt = tmp_path / "plain"
        wt.mkdir()
    else:
        script = "echo partial; exit 3" if case == "fails" else "echo never"
        _, wt = _repo_with_runner(tmp_path, script, executable=case != "not-executable")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(wt))
    told = tmp_path / "ctx"
    told.write_text("PREFACE")
    monkeypatch.setenv(hook.START_CONTEXT_ENV, str(told))
    _, out = _run(monkeypatch, capsys, {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(wt)})
    # a runner that fails still says what it printed, as the tool's own line would
    want = "PREFACE\n\npartial" if case == "fails" else "PREFACE"
    assert out["hookSpecificOutput"]["additionalContext"] == want
    # nothing told and nothing run: the hook prints nothing, the tool's JSON channel stays empty
    monkeypatch.delenv(hook.START_CONTEXT_ENV)
    told.unlink()
    if case != "fails":
        _, none = _run(monkeypatch, capsys, {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(wt)})
        assert none is None


def test_before_agent_hands_the_unread_line_the_host_agent_counted(monkeypatch, capsys):
    prompt = {"hook_event_name": "BeforeAgent", "prompt": "carry on", "session_id": "s1"}
    sent, out = _run(monkeypatch, capsys, prompt, reply={"unread": 2})
    assert sent[0]["mail"] is True and sent[0]["prompt"] is True
    assert out == {"hookSpecificOutput": {"hookEventName": "BeforeAgent", "additionalContext": mail.unread_line(2)}}
    for reply in (None, {"unread": 0}, {}):  # nothing unread, or a host agent that predates the count
        assert _run(monkeypatch, capsys, prompt, reply=reply)[1] is None
    # the doorbell's own prompt is that line already
    rung = {**prompt, "prompt": mail.unread_line(2)}
    assert _run(monkeypatch, capsys, rung, reply={"unread": 2})[1] is None
    # no other event asks for the count
    sent, out = _run(monkeypatch, capsys, {"hook_event_name": "AfterAgent"}, reply={"unread": 2})
    assert "mail" not in sent[0] and out is None


def test_an_unreached_host_agent_queues_before_agent_without_the_ask(monkeypatch, capsys):
    def down(params, timeout):
        raise OSError("no socket")

    queued: list[tuple] = []
    monkeypatch.setattr(hook, "call_agent", down)
    monkeypatch.setattr(hook.EventQueue, "append", lambda self, sid, ev: queued.append((sid, ev)))
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-g")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"hook_event_name": "BeforeAgent", "prompt": "go"})))
    assert hook.main() == 0
    assert capsys.readouterr().out == ""
    assert queued and queued[0][1]["prompt"] is True and "mail" not in queued[0][1] and "session" not in queued[0][1]


def test_the_adapter_declares_its_mail_a_turns():
    ad = adapters.get("gemini")
    assert "mail" in adapters.implements(ad)
    assert ad.mail() == adapters.MailDelivery(how="turn", event="BeforeAgent")
    assert ad.mail().how in adapters.MAIL_HOWS


@pytest.mark.integration
async def test_the_hook_rpc_counts_unread_mail_only_when_asked(agent, composerstubs, tmp_path):
    async with LocalClient() as c:
        sid = (await c.call("create", name="g", dir=str(tmp_path), adapter="composer0", unattended=True))["id"]
        assert await agent.rpc_hook(sid, state="working", prompt=True, mail=True) == {"unread": 0}
        await c.call("msg", to=sid, text="hello")
        assert await agent.rpc_hook(sid, state="working", prompt=True, mail=True) == {"unread": 1}
        assert await agent.rpc_hook(sid, state="idle") is None
        assert await agent.rpc_hook("ao-nobody", state="idle", mail=True) == {"unread": 0}
        # on a node the count is the one the home last pushed, not the node's own inbox (§4.4a, TD-963)
        agent.mode = "node"
        agent._mail_hints[sid] = (2, False, [])
        try:
            assert await agent.rpc_hook(sid, state="working", prompt=True, mail=True) == {"unread": 2}
        finally:
            agent.mode = "home"


def _older_layer() -> None:
    """The fixture's installed layer as a build before TD-3752 wrote it: no context file names."""
    doc = json.loads(gemini.MACHINE_LAYER.read_text())
    del doc["context"]
    gemini.MACHINE_LAYER.write_text(json.dumps(doc))


def test_the_layer_lists_the_brief_after_the_names_a_repo_has():
    """§4.3 *A Gemini brief goes in the system prompt* (TD-3752): `GEMINI.md` first, where memory writes go,
    and an unset variable reading as it."""
    names = gemini.layer_settings("/v/bin/shiftlead-hook")["context"]["fileName"]
    assert names == ["GEMINI.md", "AGENTS.md", "${SHIFTLEAD_GEMINI_BRIEF:-GEMINI.md}"]


def test_a_layer_that_takes_a_brief_puts_the_start_context_in_the_system_prompt(home):  # noqa: F811
    ad = GeminiAdapter(binary="/opt/gemini")
    gem = home / "g"
    (home / "home" / "profiles.yml").write_text(f"profiles:\n  gem: {{adapter: gemini, config_dir: {gem}}}\n")
    assert ad.start_context_system is True

    def launch(text: str | None, **kw):
        return ad.launch(profile="gem", prompt=None, unattended=True, cwd=home, start_context=text, **kw)

    spec = launch("PREFACE\n\nbe brief", resume=None)
    name = spec.env[gemini.BRIEF_ENV]
    assert hook.START_CONTEXT_ENV not in spec.env  # or the hook would send it a second time
    # under the login's `.gemini/`, which the tool reads the name from, and no `..` for its upward search
    assert name.startswith("shiftlead/") and ".." not in name
    f = gem / ".gemini" / name
    assert f.read_text() == "PREFACE\n\nbe brief" and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert not any("be brief" in a for a in spec.argv)
    # one brief, one name, so two starts write the same words into the tool's prompt; another brief, another
    assert launch("PREFACE\n\nbe brief", resume=None).env[gemini.BRIEF_ENV] == name
    assert launch("PREFACE\n\nbe long", resume=None).env[gemini.BRIEF_ENV] != name
    # a resume that gives none keeps the conversation's file, its brief with it
    f.unlink()
    again = launch(None, resume=spec.adapter_id, keep_context=True)
    assert again.env[gemini.BRIEF_ENV] == name and f.read_text() == "PREFACE\n\nbe brief"
    bare = launch(None, resume=None)
    assert gemini.BRIEF_ENV not in bare.env and hook.START_CONTEXT_ENV not in bare.env


def test_no_at_in_a_brief_is_read_as_a_file_import(tmp_path):
    """§4.3 (TD-3752): the tool's loader takes `@word` in a context file as an import. A word joiner stands before
    each it would take; a backtick span, a mail address and a bare `@` are left as they were."""
    text = "Ping @alice and read @AGENTS.md\n@./x\t@/etc/y; `npm i @types/node` a@b.com @ 3 @1\n```\n@z\n```"
    got = (tmp_path / ".gemini" / gemini.write_brief(tmp_path, text)).read_text(encoding="utf-8")
    j = gemini.WORD_JOINER
    assert got == (
        f"Ping {j}@alice and read {j}@AGENTS.md\n{j}@./x\t{j}@/etc/y; `npm i @types/node` a@b.com @ 3 @1\n```\n@z\n```"
    )
    assert got.replace(j, "") == text
    assert gemini.no_imports("@first word") == f"{j}@first word"  # at the text's start too


def test_an_old_brief_file_is_removed_at_a_later_launch(tmp_path):
    old = tmp_path / ".gemini" / gemini.write_brief(tmp_path, "one")
    fresh = tmp_path / ".gemini" / gemini.write_brief(tmp_path, "two")
    past = old.stat().st_mtime - gemini.BRIEF_KEEP_S - 60
    os.utime(old, (past, past))
    os.utime(fresh, (past + 120, past + 120))
    third = tmp_path / ".gemini" / gemini.write_brief(tmp_path, "three")
    assert not old.exists() and fresh.exists() and third.exists()


@pytest.mark.parametrize("installed", ["none", "older"])
def test_an_older_layer_leaves_the_brief_typed_and_the_context_the_hooks(home, installed):  # noqa: F811
    """Until the person installs the layer that lists the name, the home moves no brief (`start_context_system`
    False) and the start context is the hook's. A `keep_context` launch hands the kept file to the hook too; the
    home asks for none while `start_context_system` is False (§4.3's limit on a layer gone back)."""
    ad = GeminiAdapter(binary="/opt/gemini")
    if installed == "older":
        _older_layer()
        assert ad.start_context_system is False
        spec = ad.launch(profile="gem", resume=None, prompt=None, unattended=True, cwd=home, start_context="X")
        assert gemini.BRIEF_ENV not in spec.env
        kept = ad.launch(
            profile="gem", resume=spec.adapter_id, prompt=None, unattended=True, cwd=home, keep_context=True
        )
        assert kept.env[hook.START_CONTEXT_ENV] == spec.env[hook.START_CONTEXT_ENV]
    else:
        gemini.MACHINE_LAYER.unlink()
        assert ad.start_context_system is False


@pytest.mark.parametrize("layer", ["takes-brief", "older"])
async def test_a_members_brief_moves_for_gemini_only_under_a_layer_that_takes_it(home, layer):  # noqa: F811
    """What the home hands this adapter's `launch` (§4.3 *The shared text goes in the system prompt*, TD-1669,
    TD-3752): the brief after the preface and the moved line typed, or the brief typed as it was."""
    if layer == "older":
        _older_layer()
    brief = "You are a grinder."
    ad = GeminiAdapter(binary="/opt/gemini")
    at_home = SimpleNamespace(mode="home")  # all a fresh create's choice reads of the host agent
    made = {"template": "grinder.md"}  # a role's brief: what `prompt_from` says it was made from
    prompt, context = await HostAgent._launch_texts(at_home, ad, None, brief, made, None, None, None)
    if layer == "takes-brief":
        assert prompt == mail.BRIEF_MOVED_LINE
        assert context == {"start_context": mail.start_context_file_text(brief)}
    else:
        assert prompt == brief and context == {"start_context": mail.BRIEF_PREFACE}
