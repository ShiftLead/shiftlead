"""Test-only adapters. Imported by conftest (in-process agents) and by `_agent_child.py` (the
subprocess agent registers them at startup, since a monkeypatch cannot reach another process)."""

from sessionorc.adapters import LaunchSpec, ShellAdapter


class AgentShellStub(ShellAdapter):
    """A shell standing in for an agent: scraped as a shell is, but `agent` (design §4.3 *A record
    with no agent*, TD-665), so what the host agent types only into an agent — mail, the wrap-up,
    a policy's line, a derived claim — reaches it. A test that means a shell names `shell`."""

    name = "agentshell"
    agent = True
    permission_channel = True  # an agent's permission is answered through the hook, as Claude Code's (TD-785)


class HookFedStub:
    """A hook-fed adapter that never scrapes: queued or RPC'd hook events alone set its state.
    A scraped adapter (shell) would have the tick overwrite a hook's `needs-you` with `idle`
    on the next classify, which is a flake, not a bug: hooks are for tools, not shells."""

    name = "hookstub"
    state_source = "hook"

    def launch(self, *, profile, resume, prompt, unattended, cwd, name=""):
        return LaunchSpec(argv=["bash", "--norc"])

    rules = None  # a `sessionorc.screen.Manifest` set by a test: screen rules for the stub (TD-015)

    def classify(self, pane, tail):
        return None

    def explain(self, tail):
        return self.rules.explain(tail) if self.rules else None

    usage_value = None  # set by a test: what `usage_for` reports for every profile (TD-001)
    usage_asked: list = []  # the profiles `usage_for` was asked through, in order (TD-122)
    accounts: dict = {}  # set by a test: profile → account; one it does not name keys on the profile
    label = "Stub"  # the tool's display name (design §4.3, TD-122)

    def usage_for(self, profile):
        self.usage_asked.append(profile)
        return self.usage_value

    spend_turns: list = []  # set by a test: the turns `spend` reports past any cursor (TD-151)

    def spend(self, profile, cursors=None):
        """A test adapter that reports turns (§4.3 *Spend per turn*): every turn in `spend_turns`
        whose `offset` is at or past its `source`'s cursor, and the cursors moved past them."""
        cursors = dict(cursors or {})
        turns = [t for t in self.spend_turns if t["offset"] >= cursors.get(t["source"], 0)]
        for t in turns:
            cursors[t["source"]] = max(cursors.get(t["source"], 0), t["offset"] + 1)
        return {"turns": turns, "cursors": cursors, "reason": "ok"}

    def account_for(self, profile):
        """A profile the test names (in `accounts` or `billing`) is the stub's, its account its own name
        where `accounts` gives none, as a real adapter answers for a profile of `profiles.yml` (§4.3)."""
        return self.accounts.get(profile) or (profile if profile in self.billing else None)

    billing: dict = {}  # set by a test: profile → {billing, prices}; one it does not name is a subscription

    def billing_for(self, profile):
        return self.billing.get(profile)

    def profiles(self):
        """The profiles the test names, each `{name, account, billing}` (§4.3 `profiles()`, TD-1581)."""
        return [
            {
                "name": n,
                "account": self.account_for(n),
                "billing": (self.billing.get(n) or {}).get("billing") or "subscription",
            }
            for n in sorted({*self.accounts, *self.billing})
        ]

    external = []  # set by a test: `ExternalSession`s the stub sees outside shiftlead (TD-010 a)

    def external_sessions(self):
        return list(self.external)


class ComposerStub(HookFedStub):
    """A hook-fed adapter whose pane runs `_composer_child.py` and that can read its composer
    (`composer(tail_raw)`, design §4.3), so `send`'s confirm-and-retry can be tested without a
    real tool (TD-027). `swallow` is passed to the child: Enters lost after each paste."""

    def __init__(self, swallow: int):
        self.swallow = swallow
        self.name = f"composer{swallow}"

    def launch(self, *, profile, resume, prompt, unattended, cwd, name=""):
        import sys
        from pathlib import Path

        return LaunchSpec(argv=[sys.executable, str(Path(__file__).with_name("_composer_child.py")), str(self.swallow)])

    def composer(self, tail_raw):
        from sessionorc.screen import painted_text

        for row in reversed(tail_raw):
            text = painted_text(row).rstrip()
            if text == ">>" or text.startswith(">> "):
                return text[2:].strip()
        return None


def refuse_home_binaries(bin_dir, set_to=setattr) -> None:
    """Point the two adapters that look for their tool in the person's home, past `PATH`, at the stand-ins in
    `bin_dir` (TD-2448): Grok's install link and Gemini's npm prefix. The registered adapters are set too, since
    Grok's takes its path when it is made."""
    from pathlib import Path

    from sessionorc import adapters
    from shiftlead.adapters import gemini, grok

    set_to(grok, "BINARY", Path(bin_dir) / "grok")
    set_to(gemini, "NPM_BINARY", Path(bin_dir) / "gemini")
    adapters.load_all()
    if made := adapters._REGISTRY.get("grok"):
        set_to(made, "binary", str(grok.BINARY))
