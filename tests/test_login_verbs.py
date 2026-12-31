"""The `ao login` and `ao account` verbs (design §4.2b *Controls and verbs*, TD-1974): each edit on the file, the
rules that refuse one, the RPCs as a person's own acts refused before the switch-over, and the CLI's calls."""

from __future__ import annotations

import pytest
import yaml

from sessionorc import logins


def _data() -> dict:
    d = logins.empty()
    d["logins"]["claude-code:paul"] = {"folder": "/h/.claude", "account": "claude-code:paul-k"}
    d["logins"]["claude-code:grind"] = {"folder": "/h/.claude-grind", "account": "claude-code:paul-k"}
    d["logins"]["gemini:paul"] = {"folder": "/h"}
    d["logins"]["claude-code:api"] = {"folder": "/h/.claude-api"}
    d["accounts"]["claude-code:paul-k"] = {"label": "Paul"}
    return d


def test_a_label_and_a_note_are_one_line_and_none_clears_them():
    d = _data()
    assert logins.label_login(d, "grind", "work laptop") == "claude-code:grind labelled 'work laptop'"
    assert d["logins"]["claude-code:grind"]["label"] == "work laptop"
    assert "label cleared" in logins.label_login(d, "claude-code:grind", "")
    assert "label" not in d["logins"]["claude-code:grind"]
    with pytest.raises(logins.LoginError, match="more than one login"):
        logins.label_login(d, "paul", "x")  # two tools have it: say which
    with pytest.raises(logins.LoginError, match="one line"):
        logins.note_login(d, "grind", "a\nb")
    with pytest.raises(logins.LoginError, match="at most"):
        logins.label_login(d, "grind", "x" * (logins.LABEL_MAX + 1))
    assert "note set" in logins.note_login(d, "gemini:paul", "the free tier")
    assert d["logins"]["gemini:paul"]["note"] == "the free tier"
    assert "note cleared" in logins.note_login(d, "gemini:paul", None)
    with pytest.raises(logins.LoginError, match="no login nobody"):
        logins.note_login(d, "nobody", "x")


def test_a_write_over_a_newer_version_is_refused():
    d = _data()
    old = logins.version(d["logins"]["claude-code:grind"])
    logins.label_login(d, "grind", "one", old)
    with pytest.raises(logins.LoginError, match="changed since this page read it — reload"):
        logins.label_login(d, "grind", "two", old)


def test_an_account_label_names_a_live_key_and_an_empty_entry_leaves_accounts():
    d = _data()
    assert "labelled 'Paul K'" in logins.label_account(d, "claude-code:paul-k", "Paul K")
    assert "labelled 'own'" in logins.label_account(d, "claude-code:api", "own")  # a derived key is an account too
    assert "label cleared" in logins.label_account(d, "claude-code:api", None)
    assert "claude-code:api" not in d["accounts"]
    with pytest.raises(logins.LoginError, match="no account claude-code:nobody"):
        logins.label_account(d, "claude-code:nobody", "x")


def _rules(**kw):
    return {"default_home": False, "spends": True, "families": ["opus", "sonnet"]} | kw


def test_settings_follow_the_profile_rules():
    d = _data()
    ok = logins.set_setting
    with pytest.raises(logins.LoginError, match="belong to a metered login"):
        ok(d, "api", "prices", {"input": 3}, **_rules())
    assert ok(d, "api", "billing", "metered", **_rules()) == "claude-code:api billing set"
    assert ok(d, "api", "prices", {"input": 3, "output": 15}, **_rules()) == "claude-code:api prices set"
    assert d["logins"]["claude-code:api"]["prices"] == {"input": 3.0, "output": 15.0}
    for bad, words in (
        ({"tokens": 1}, "not a token kind"),
        ({"input": -1}, "price per million"),
        ({"input": float("nan")}, "price per million"),
        ({"input": float("inf")}, "price per million"),
        ([1], "a mapping"),
    ):
        with pytest.raises(logins.LoginError, match=words):
            ok(d, "api", "prices", bad, **_rules())
    with pytest.raises(logins.LoginError, match="clear them"):
        ok(d, "api", "billing", "subscription", **_rules())
    with pytest.raises(logins.LoginError, match="clear them"):
        ok(d, "api", "billing", "", **_rules())
    with pytest.raises(logins.LoginError, match="default home"):
        ok(d, "claude-code:paul", "billing", "metered", **_rules(default_home=True))
    d["logins"]["claude-code:other"] = {"folder": "/h/.claude-grind", "account": "claude-code:someone"}
    with pytest.raises(logins.LoginError, match="shares its folder with claude-code:other, another account"):
        ok(d, "grind", "billing", "metered", **_rules())
    del d["logins"]["claude-code:other"]
    with pytest.raises(logins.LoginError, match="not a login's setting"):
        ok(d, "grind", "bogus", "", **_rules())  # an unknown key is refused before a clear
    with pytest.raises(logins.LoginError, match="reports no spend"):
        ok(d, "grind", "billing", "metered", **_rules(spends=False))
    with pytest.raises(logins.LoginError, match="subscription, not 'free'|subscription or metered, not 'free'"):
        ok(d, "grind", "billing", "free", **_rules())
    assert ok(d, "grind", "extra_args", ["--x"], **_rules()) == "claude-code:grind extra_args set"
    with pytest.raises(logins.LoginError, match="list of arguments"):
        ok(d, "grind", "unattended_args", "--x", **_rules())
    assert ok(d, "grind", "permission_wait", 600, **_rules()) == "claude-code:grind permission_wait set"
    for bad in (-1, True, "600"):
        with pytest.raises(logins.LoginError, match="seconds"):
            ok(d, "grind", "permission_wait", bad, **_rules())
    assert ok(d, "grind", "pin", "sonnet", **_rules()) == "claude-code:grind pin set"
    with pytest.raises(logins.LoginError, match="not a family"):
        ok(d, "grind", "pin", "haiku", **_rules())
    with pytest.raises(logins.LoginError, match="no model families read yet"):
        ok(d, "grind", "pin", "sonnet", **_rules(families=None))
    assert ok(d, "grind", "pin", None, **_rules()) == "claude-code:grind pin cleared"
    assert "pin" not in d["logins"]["claude-code:grind"]
    with pytest.raises(logins.LoginError, match="not a login's setting"):
        ok(d, "grind", "folder", "/x", **_rules())


def test_naming_an_account_takes_a_key_or_a_name_and_refuses_a_retired_name():
    d = _data()
    assert logins.join(d, "api", "work") == "claude-code:api joined claude-code:work"
    assert d["logins"]["claude-code:api"]["account"] == "claude-code:work"
    assert logins.join(d, "api", "claude-code:api") == "claude-code:api joined claude-code:api"
    assert "account" not in d["logins"]["claude-code:api"]  # its own derived key is never written
    with pytest.raises(logins.LoginError, match="under claude-code:api already"):
        logins.join(d, "api", "api")
    with pytest.raises(logins.LoginError, match="an account of gemini"):
        logins.join(d, "api", "gemini:x")
    with pytest.raises(logins.LoginError, match="not an account name"):
        logins.join(d, "api", "a b")
    d["forgotten"]["claude-code:old"] = {"folder": "/o", "account": "claude-code:gone"}
    with pytest.raises(logins.LoginError, match="forgotten account's key"):
        logins.join(d, "api", "gone")
    with pytest.raises(logins.LoginError, match="forgotten account's key"):
        logins.join(d, "api", "held", reserve_keys=["claude-code:held"])  # a reserve with no login retires it too
    assert logins.join(d, "api", "claude-code:gone") == "claude-code:api joined claude-code:gone"  # rejoined
    d["accounts"]["claude-code:gone"] = {"label": "old"}
    logins.join(d, "api", "work")
    assert "claude-code:gone" not in d["accounts"]  # its last login left it: its entry leaves too


def test_naming_an_account_is_refused_where_the_matches_would_disagree():
    d = _data()
    a, b = "claude-code\0a", "claude-code\0b"
    m = {"claude-code:paul": a, "claude-code:grind": a, "claude-code:api": b}
    with pytest.raises(logins.LoginError, match="under claude-code:paul-k and reads another account"):
        logins.join(d, "api", "paul-k", matches=m)
    m["claude-code:api"] = a
    with pytest.raises(logins.LoginError, match="reads the same account as claude-code:api"):
        logins.join(d, "api", "work", matches=m)
    assert logins.join(d, "api", "paul-k", matches=m) == 'claude-code:api joined claude-code:paul-k (shown as "Paul")'


def test_a_join_keeps_a_metered_logins_folder_its_accounts_alone():
    """§4.2a: a login sharing a metered login's folder never moves to another account, nor the metered one off its
    sharers' account; a folder shared by subscription logins alone moves freely."""
    d = _data()
    d["logins"]["claude-code:api2"] = {"folder": "/h/.claude-api"}  # shares api's folder, under its own key
    logins.join(d, "api2", "claude-code:api")
    assert logins.set_setting(d, "api", "billing", "metered", **_rules()) == "claude-code:api billing set"
    with pytest.raises(logins.LoginError, match="claude-code:api is metered"):
        logins.join(d, "api2", "work")  # the sharer leaves the metered login's account
    with pytest.raises(logins.LoginError, match="claude-code:api is metered"):
        logins.join(d, "api", "work")  # the metered login leaves its sharer's account
    logins.set_setting(d, "api", "billing", None, **_rules())
    assert logins.join(d, "api2", "work") == "claude-code:api2 joined claude-code:work"


def test_a_join_keeps_a_pin_its_new_account_offers_and_clears_any_other():
    fam = {"claude-code:paul-k": ["opus", "sonnet"], "claude-code:other": ["haiku"]}.get
    d = _data()
    d["logins"]["claude-code:api"]["pin"] = "sonnet"
    assert (
        logins.join(d, "api", "claude-code:paul-k", families=fam)
        == 'claude-code:api joined claude-code:paul-k (shown as "Paul")'
    )
    assert d["logins"]["claude-code:api"]["pin"] == "sonnet"
    got = logins.join(d, "api", "other", families=fam)
    assert (
        got == "claude-code:api joined claude-code:other; its pin sonnet cleared, as claude-code:other offers no sonnet"
    )
    assert "pin" not in d["logins"]["claude-code:api"]
    d["logins"]["claude-code:api"]["pin"] = "haiku"
    got = logins.join(d, "api", "fresh", families=fam)  # a new key: no read can have its families
    assert got.endswith("as claude-code:fresh is a new account no read has yet: pin it once it is signed in")
    assert "pin" not in d["logins"]["claude-code:api"]
    d["logins"]["claude-code:grind"]["pin"] = "opus"
    got = logins.join(d, "grind", "claude-code:fresh", families=fam)  # a live account whose families are unread
    assert got.endswith("its pin opus cleared, as claude-code:fresh's families are not read yet: Check again, then pin")


def test_forget_moves_a_login_to_forgotten_and_its_last_account_leaves():
    d = _data()
    with pytest.raises(logins.LoginError, match="while ao-x-w use it"):
        logins.forget(d, "grind", in_use=["ao-x-w"])
    assert logins.forget(d, "grind") == "claude-code:grind forgotten"
    assert d["forgotten"]["claude-code:grind"] == {"folder": "/h/.claude-grind", "account": "claude-code:paul-k"}
    assert "claude-code:paul-k" in d["accounts"]  # another login is still under it
    logins.forget(d, "claude-code:paul")
    assert "claude-code:paul-k" not in d["accounts"]
    assert "claude-code:paul-k" in logins.retired(d)


def _same(a, b):
    return str(a) == str(b)


def test_add_names_a_folder_a_login_and_a_forgotten_folder_takes_back_its_name():
    from pathlib import Path

    d = _data()
    kw = {"tools": ["claude-code", "gemini"], "same": _same}
    assert logins.add(d, "claude-code", Path("/h/.claude-new"), "new", **kw) == (
        "claude-code:new",
        "claude-code:new added",
    )
    assert d["logins"]["claude-code:new"] == {"folder": "/h/.claude-new"}
    with pytest.raises(logins.LoginError, match="claude-code:grind's folder already"):
        logins.add(d, "claude-code", Path("/h/.claude-grind"), "other", **kw)
    with pytest.raises(logins.LoginError, match="a login on this host already"):
        logins.add(d, "claude-code", Path("/h/.claude-x"), "grind", **kw)
    with pytest.raises(logins.LoginError, match="name the new login"):
        logins.add(d, "claude-code", Path("/h/.claude-x"), None, **kw)
    logins.forget(d, "grind")
    with pytest.raises(logins.LoginError, match="forgotten login's name"):
        logins.add(d, "claude-code", Path("/h/.claude-x"), "grind", **kw)  # never another folder's
    with pytest.raises(logins.LoginError, match="takes back its name, grind"):
        logins.add(d, "claude-code", Path("/h/.claude-grind"), "work", **kw)
    assert logins.add(d, "claude-code", Path("/h/.claude-grind"), None, **kw)[1] == (
        'claude-code:grind added back under claude-code:paul-k (shown as "Paul")'
    )
    assert d["logins"]["claude-code:grind"]["account"] == "claude-code:paul-k" and not d["forgotten"]
    with pytest.raises(logins.LoginError, match="grind is claude-code:grind's name on this host"):
        logins.add(d, "gemini", Path("/h/.claude-grind"), "grind", **kw)  # unique on its host, across tools
    logins.forget(d, "claude-code:grind")
    assert (
        logins.add(d, "claude-code", Path("/h/.claude-grind"), None, "grind", **kw)[1] == "claude-code:grind added back"
    )
    assert "account" not in d["logins"]["claude-code:grind"]  # its own account, named over the old one


def test_add_names_its_account_up_front_and_suggests_a_free_name():
    from pathlib import Path

    d = _data()
    kw = {"tools": ["claude-code"], "same": _same}
    assert (
        logins.add(d, "claude-code", Path("/a"), "a", "paul-k", **kw)[1]
        == 'claude-code:a added under claude-code:paul-k (shown as "Paul")'
    )
    with pytest.raises(logins.LoginError, match="an account of gemini"):
        logins.add(d, "claude-code", Path("/b"), "b", "gemini:x", **kw)
    logins.forget(d, "api")  # claude-code:api, an account of its own, is retired with it
    with pytest.raises(logins.LoginError, match="forgotten account's key"):
        logins.add(d, "claude-code", Path("/c"), "c", "api", **kw)
    assert logins.add(d, "claude-code", Path("/c"), "c", "claude-code:api", **kw)[1].endswith("under claude-code:api")
    assert logins.add(d, "claude-code", Path("/d"), None, suggested="paul", **kw)[0] == "claude-code:paul-2"
    assert logins.add(d, "claude-code", Path("/e"), "e", "claude-code:e", **kw)[1] == "claude-code:e added"


def test_the_cli_calls_each_verb(monkeypatch, capsys):
    from shiftlead import cli

    asked = []
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: asked.append((m, k)) or {"change": f"{m} done"})
    p = cli.build_parser()
    for argv in (
        ["login", "label", "grind", "work laptop"],
        ["login", "label", "grind"],
        ["account", "label", "claude-code:paul-k", "Paul"],
        ["login", "account", "api", "work"],
        ["login", "set", "api", "prices", "{input: 3, output: 15}"],
        ["login", "set", "api", "pin", ""],
        ["login", "note", "api", "the", "key", "account"],
        ["login", "forget", "api"],
        ["login", "add", "claude-code", "--path", "~/.claude-w", "--name", "w", "--account", "paul-k"],
    ):
        a = p.parse_args(argv)
        assert a.fn(a) == 0, argv
    assert asked == [
        ("login_label", {"login": "grind", "label": "work laptop"}),
        ("login_label", {"login": "grind", "label": None}),
        ("account_label", {"key": "claude-code:paul-k", "label": "Paul"}),
        ("login_account", {"login": "api", "account": "work"}),
        ("login_set", {"login": "api", "key": "prices", "value": {"input": 3, "output": 15}}),
        ("login_set", {"login": "api", "key": "pin", "value": None}),
        ("login_note", {"login": "api", "text": "the key account"}),
        ("login_forget", {"login": "api"}),
        ("login_add", {"tool": "claude-code", "path": "~/.claude-w", "name": "w", "account": "paul-k"}),
    ]
    assert "login_forget done" in capsys.readouterr().out


def test_add_takes_a_billing_with_the_add_and_on_a_node_after_it(monkeypatch, capsys):
    """TD-3822: a refusal on a node says the login stands."""
    from sessionorc.client import AgentError
    from shiftlead import cli

    asked = []

    def call(method, **k):
        asked.append((method, k.get("billing") or k.get("value")))
        if method == "login_set":
            raise AgentError("its tool reports no spend")
        return {"change": "added", "login": "grok:g"}

    monkeypatch.setattr(cli, "call_sync", call)
    argv = ["login", "add", "grok", "--name", "g", "--billing", "metered"]
    a = cli.build_parser().parse_args(argv)
    assert a.fn(a) == 0 and asked == [("login_add", "metered")]
    asked.clear()
    a = cli.build_parser().parse_args([*argv, "--host", "n1"])
    assert a.fn(a) == 1 and asked == [("login_add", None), ("login_set", "metered")]
    assert "grok:g was added, but its billing was not set" in capsys.readouterr().err


def _verbs(tmp_path) -> dict:
    """Each login verb, with the arguments a call of it takes."""
    return {
        "login_label": {"login": "grind", "label": "x"},
        "account_label": {"key": "claude-code:paul-k", "label": "x"},
        "login_note": {"login": "grind", "text": "x"},
        "login_set": {"login": "grind", "key": "permission_wait", "value": 60},
        "login_account": {"login": "grind", "account": "work"},
        "login_forget": {"login": "grind"},
        "login_shell": {"login": "grind"},
        "login_add": {"tool": "claude-code", "path": str(tmp_path / "made"), "name": "made"},
    }


@pytest.mark.first_shape
@pytest.mark.integration
async def test_the_verbs_are_refused_before_the_switch(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc.client import AgentError, LocalClient

    await park_ticks(agent)
    async with LocalClient() as c:
        for m, k in _verbs(tmp_path).items():
            with pytest.raises(AgentError, match="no logins until the switch-over"):
                await c.call(m, **k)
        assert not (tmp_path / "made").exists()  # refused before the switch: no folder made


@pytest.mark.integration
async def test_the_verbs_are_the_persons(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc import paths
    from sessionorc.client import AgentError, LocalClient

    await park_ticks(agent)
    calls = _verbs(tmp_path)
    async with LocalClient() as c:
        logins.save(_data(), "fixture", paths.home())
        assert (await c.call("login_set", login="grind", key="permission_wait", value=60))["change"] == (
            "claude-code:grind permission_wait set"
        )
        await c.call("login_label", login="grind", label="work laptop")
        await c.call("account_label", key="claude-code:paul-k", label="Paul K")
        on_disk = yaml.safe_load(logins.path(paths.home()).read_text())
        assert on_disk["logins"]["claude-code:grind"] == {
            "folder": "/h/.claude-grind",
            "account": "claude-code:paul-k",
            "label": "work laptop",
            "permission_wait": 60,
        }
        assert on_disk["accounts"]["claude-code:paul-k"] == {"label": "Paul K"}
        assert agent._tools_kept is None  # a write drops the kept read: the page reads afresh
        agent._tools_kept = {
            "tools": [
                {
                    "adapter": "claude-code",
                    "logins": [{"name": "grind", "account": "k"}],
                    "accounts": [{"key": "k", "models": {"families": ["sonnet"]}}],
                }
            ]
        }
        await c.call("login_note", login="grind", text="x")  # drops the kept read again
        kept = agent._tools_kept
        agent.rpc_tools = lambda: _reread(agent, kept)
        assert (await c.call("login_set", login="grind", key="pin", value="sonnet"))["change"].endswith("pin set")
        async with LocalClient(caller="ao-repo-worker") as w:
            for m, k in calls.items():
                with pytest.raises(AgentError, match="ao-repo-worker cannot"):
                    await w.call(m, **k)
        assert (await c.call("login_forget", login="grind"))[
            "change"
        ] == 'claude-code:grind (shown as "work laptop") forgotten'
        assert "claude-code:grind" in yaml.safe_load(logins.path(paths.home()).read_text())["forgotten"]


async def _reread(agent, kept):
    agent._tools_kept = {
        "tools": [
            {
                "adapter": "claude-code",
                "logins": [{"name": "grind", "account": "k"}],
                "accounts": [{"key": "k", "models": {"families": ["sonnet"]}}],
            }
        ]
    }
    return agent._tools_kept


@pytest.mark.integration
async def test_login_set_refuses_a_metered_grok_login(agent, tmp_path):
    from sessionorc import paths
    from sessionorc.client import AgentError, LocalClient

    d = logins.empty()
    d["logins"]["grok:g"] = {"folder": str(tmp_path / "g")}
    logins.save(d, "fixture", paths.home())
    async with LocalClient() as c:
        with pytest.raises(AgentError, match="grok:g cannot be metered: its tool reports no spend"):
            await c.call("login_set", login="g", key="billing", value="metered")
    assert "billing" not in logins.load(paths.home())["logins"]["grok:g"]


@pytest.mark.integration
async def test_add_uses_a_home_makes_an_empty_folder_one_and_opens_its_shell(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc import naming, paths
    from sessionorc.client import AgentError, LocalClient

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())
    home = tmp_path / "signed"
    home.mkdir()
    (home / ".credentials.json").write_text("{}")
    full = tmp_path / "full"
    full.mkdir()
    (full / "notes.txt").write_text("x")
    async with LocalClient() as c:
        got = await c.call("login_add", tool="claude-code", path=str(home), name="signed")
        assert got["change"] == "claude-code:signed added" and "shell" not in got  # a home: used, no shell
        made = tmp_path / "new"
        got = await c.call("login_add", tool="claude-code", path=str(made), name="fresh", account="paul-k")
        assert got["login"] == "claude-code:fresh" and made.is_dir() and made.stat().st_mode & 0o777 == 0o700
        assert got["shell"]["id"] == naming.tools_id("claude-code", "fresh")  # made: its shell opens for Sign in
        with pytest.raises(AgentError, match="neither a claude-code home nor an empty folder"):
            await c.call("login_add", tool="claude-code", path=str(full), name="full")
        with pytest.raises(AgentError, match="not a full path"):
            await c.call("login_add", tool="claude-code", path="rel/dir", name="rel")
        with pytest.raises(AgentError, match="no tool 'nope'"):
            await c.call("login_add", tool="nope", path=str(tmp_path / "n"), name="n")
        on_disk = yaml.safe_load(logins.path(paths.home()).read_text())["logins"]
        assert on_disk["claude-code:fresh"] == {"folder": str(made), "account": "claude-code:paul-k"}
        assert on_disk["claude-code:signed"] == {"folder": str(home)}


@pytest.mark.integration
async def test_add_with_a_billing_sets_it_first_and_types_the_sign_in_it_takes(agent, tmp_path):
    """TD-3822: billing and prices land in the add's own write, so the shell signs in the way they say, and a refused
    one adds no login and makes no folder; Sign in again types the same, and a signed-in login's shell does not."""
    from conftest import park_ticks

    from sessionorc import naming, paths
    from sessionorc.client import AgentError, LocalClient

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())
    made, sid = tmp_path / "new", naming.tools_id("claude-code", "api2")
    async with LocalClient() as c:
        with pytest.raises(AgentError):
            await c.call(
                "login_add", tool="claude-code", path=str(made), name="api2", billing="metered", prices={"x": 1}
            )
        assert not made.exists() and "claude-code:api2" not in logins.load(paths.home())["logins"]
        prices = {"input": 4, "output": 20}
        got = await c.call(
            "login_add", tool="claude-code", path=str(made), name="api2", billing="metered", prices=prices
        )
        entry = logins.load(paths.home())["logins"]["claude-code:api2"]
        assert entry["billing"] == "metered" and entry["prices"] == prices
        assert got["account"] == logins.account_of("claude-code:api2", entry)
        assert agent.sessions[sid].sends[0].text == "claude auth login --console"

        async def pressed(state):  # Sign in or Open a shell here, on the read as it stands
            await c.call("close", id=sid)
            card = {"adapter": "claude-code", "logins": [{"name": "api2", "state": state}]}
            agent._tools_kept = {"tools": [card]}
            await c.call("login_shell", login="api2")
            return agent.sessions[sid].sends[-1].text

        assert await pressed("sign_in_again") == "claude auth login --console"
        assert await pressed("signed_in") == "claude"


@pytest.mark.integration
async def test_a_key_only_default_home_s_found_row_is_one_add_takes(agent, tmp_path, monkeypatch):
    """A default `~/.claude` signed in by an `ANTHROPIC_API_KEY` in its `settings.json` alone, its sign-in record
    `~/.claude.json` outside the folder, draws a found row, and **Add** on it takes the folder (design §4.2b
    `is_home`, TD-3000); with no record a launch has read, it draws none, and a repo's `.claude/` of settings alone is
    still no home."""
    from conftest import park_ticks

    from sessionorc import adapters, paths, tools
    from sessionorc.client import AgentError, LocalClient

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())
    user = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # the default home is `~/.claude`
    ad = adapters.get("claude-code")
    monkeypatch.setattr(ad, "find", lambda: "/bin/claude")
    default = user / ".claude"
    default.mkdir(parents=True)
    (default / "settings.json").write_text('{"env": {"ANTHROPIC_API_KEY": "sk-test"}}')
    (default / "projects").mkdir()  # not empty: a home or nothing

    def found() -> list[str]:
        [card] = [t for t in tools.read(b"s" * 32, home=paths.home())["tools"] if t["adapter"] == "claude-code"]
        return [f["folder"] for f in card["found"]]

    assert ad.credentials_ok(default) is True and found() == []  # no record a launch reads: no row Add refuses
    (user / ".claude.json").write_text('{"numStartups": 1}')  # what a launch on `~/.claude` writes, no account
    assert found() == [str(default)]
    repo = tmp_path / "repo" / ".claude"
    repo.mkdir(parents=True)
    (repo / "settings.json").write_text('{"env": {"ANTHROPIC_API_KEY": "sk-test"}}')
    assert ad.credentials_ok(repo) is True and ad.is_home(repo) is False  # settings alone are never a home
    async with LocalClient() as c:
        with pytest.raises(AgentError, match="neither a claude-code home nor an empty folder"):
            await c.call("login_add", tool="claude-code", path=str(repo), name="repo")
        got = await c.call("login_add", tool="claude-code", path=found()[0], name="key")
        assert got["change"] == "claude-code:key added" and "shell" not in got  # a home: used, no shell
    assert found() == []  # a login now: the row is gone
    on_disk = yaml.safe_load(logins.path(paths.home()).read_text())["logins"]
    assert on_disk["claude-code:key"] == {"folder": str(default)}


async def test_forget_and_naming_an_account_read_what_runs_and_what_is_retired(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc import paths
    from sessionorc.client import AgentError, LocalClient
    from sessionorc.models import Session

    await park_ticks(agent)
    d = _data()
    d["logins"]["claude-code:api"]["pin"] = "sonnet"
    d["forgotten"]["claude-code:gone"] = {"folder": "/h/.claude-gone", "account": "claude-code:gone"}
    logins.save(d, "fixture", paths.home())
    (paths.home() / "settings.yml").write_text('usage_gate: {"claude-code:old": {week: 5}}\n')
    s = Session(id="ao-x-run", name="run", kind="interactive", adapter="claude-code", dir="/w/run")
    s.state, s.host, s.profile = "working", agent.host, "grind"
    agent.sessions[s.id] = s
    kept = {
        "tools": [
            {
                "adapter": "claude-code",
                "logins": [],
                "accounts": [{"key": "claude-code:paul-k", "models": {"families": ["opus"]}}],
            }
        ]
    }

    async def reread():  # a write drops the kept read: a join on a pinned login reads it afresh
        agent._tools_kept = kept
        return kept

    agent.rpc_tools = reread
    async with LocalClient() as c:
        with pytest.raises(AgentError, match="claude-code:grind cannot be forgotten while ao-x-run use it"):
            await c.call("login_forget", login="grind")
        s.profile, s.login = None, "claude-code:grind"  # a launch on the login writes its key (TD-2320)
        with pytest.raises(AgentError, match="claude-code:grind cannot be forgotten while ao-x-run use it"):
            await c.call("login_forget", login="grind")
        s.state = "exited"  # ended: nothing runs on it
        assert (await c.call("login_forget", login="grind"))["change"] == "claude-code:grind forgotten"
        for name in ("old", "gone"):  # a reserve's key and a forgotten login's: retired, refused by name
            with pytest.raises(AgentError, match=f"claude-code:{name} is a forgotten account's key"):
                await c.call("login_account", login="api", account=name)
        agent._tools_memory.last.update({"claude-code:api": "a@x", "claude-code:paul": "b@x"})
        with pytest.raises(AgentError, match="claude-code:paul is under claude-code:paul-k and reads another account"):
            await c.call("login_account", login="api", account="paul-k")
        agent._tools_memory.last["claude-code:paul"] = "a@x"
        got = await c.call("login_account", login="api", account="paul-k")
        assert got["change"] == (
            'claude-code:api joined claude-code:paul-k (shown as "Paul"); its pin sonnet cleared, '
            'as claude-code:paul-k (shown as "Paul") offers no sonnet'
        )
        with pytest.raises(AgentError, match="claude-code:paul reads the same account as claude-code:api"):
            await c.call("login_account", login="api", account="claude-code:old")
        agent._tools_memory.last.clear()  # no match read: nothing to disagree with
        assert (await c.call("login_account", login="api", account="claude-code:old"))["change"] == (
            "claude-code:api joined claude-code:old"  # its full key rejoins it deliberately
        )


@pytest.mark.integration
async def test_forget_is_refused_while_the_directors_record_lists_the_login(agent):
    """TD-2329, design §4.2b *⋯ on a login*: the home reads `director:`'s list from the director's record (a seat on
    `prompt` with no `builtin`), live or not; a superseded record's old list and a built-in prompts seat's do not
    refuse, nor does a seat on another trigger; a home with no settings file still reads the record (TD-2330); and a
    node is not refused for the home's lists."""
    from conftest import park_ticks

    from sessionorc import paths, settings
    from sessionorc.client import AgentError, LocalClient
    from sessionorc.models import Session

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())

    def record(name: str, **kw) -> Session:
        s = Session(id=f"ao-x-{name}", name=name, kind="interactive", adapter="claude-code", dir="/w")
        s.state, s.host, s.seat, s.seat_model = "exited", agent.host, {"trigger": "prompt"}, "opus"
        for k, v in kw.items():
            setattr(s, k, v)
        agent.sessions[s.id] = s
        return s

    record("old", login_list=["claude-code:api"], superseded_by="ao-x-director")  # a resume's old list
    record("prompts", login_list=["claude-code:api"], builtin="prompts")  # a built-in seat on prompt
    record("stage", login_list=["claude-code:api"], seat={"trigger": "prs"})  # a seat on another trigger (TD-2330)
    record("director", login_list=["claude-code:grind"])  # between fills: no session live
    async with LocalClient() as c:
        with pytest.raises(AgentError, match="claude-code:grind cannot be forgotten while the director use it"):
            await c.call("login_forget", login="grind")
        # no settings.yml: the director's record is still read (TD-2330)
        settings.settings_file().unlink(missing_ok=True)
        with pytest.raises(AgentError, match="claude-code:grind cannot be forgotten while the director use it"):
            await c.call("login_forget", login="grind")
        assert (await c.call("login_forget", login="api"))["change"] == "claude-code:api forgotten"
        mode, agent.mode = agent.mode, "node"  # a node cannot read the home's lists: not refused for them
        try:
            assert (await c.call("login_forget", login="grind"))["change"] == "claude-code:grind forgotten"
        finally:
            agent.mode = mode


def test_a_reserve_moves_to_the_account_its_last_login_joins():
    from sessionorc import settings

    def gate(**g):
        return {"usage_gate": g}

    doc = gate(**{"claude-code:api": {"week": 5, "5h": {"per_day": 3}, "day": "$5"}})
    said = settings.move_reserve(doc, "claude-code:api", "claude-code:paul-k", False)
    assert doc == gate(**{"claude-code:paul-k": {"week": 5, "5h": {"per_day": 3}}})
    assert said == [
        "claude-code:paul-k takes claude-code:api's 5h reserve 3/day",
        "claude-code:api's day reserve $5 is dropped: claude-code:paul-k takes it nowhere, as it does not fit its "
        "billing",
        "claude-code:paul-k takes claude-code:api's week reserve 5",
    ]
    doc = gate(**{"a:x": {"week": 5, "day": 20}, "a:y": {"week": 10, "day": 7, "5h": 1}})
    said = settings.move_reserve(doc, "a:x", "a:y", False)  # the larger percent kept, the joined one's on a tie
    assert doc == gate(**{"a:y": {"week": 10, "day": 20, "5h": 1}})
    assert said == ["a:y takes a:x's day reserve 20 over its own 7", "a:y keeps its week reserve 10 over a:x's 5"]
    doc = gate(**{"a:x": {"day": "$5", "week": "$9"}, "a:y": {"day": "$8", "week": "2M tok"}})
    settings.move_reserve(doc, "a:x", "a:y", True)  # metered: the smaller amount, money before tokens
    assert doc == gate(**{"a:y": {"day": "$5", "week": "$9"}})
    doc = gate(**{"a:x": {"day": 5}})
    assert settings.move_reserve(doc, "a:x", "a:y", None) == [
        "a:x's day reserve 5 is dropped: a:y takes it nowhere, as its logins disagree on billing"
    ]
    assert doc == gate()
    assert settings.move_reserve(gate(**{"a:y": {"day": 5}}), "a:x", "a:y", False) is None  # none to move


@pytest.mark.integration
async def test_a_join_that_empties_an_account_moves_its_reserve(agent, tmp_path):
    from conftest import park_ticks

    from sessionorc import paths
    from sessionorc import settings as settings_mod
    from sessionorc.client import LocalClient

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())
    (paths.home() / "settings.yml").write_text(
        'usage_gate: {"claude-code:api": {week: 20, day: "$5"}, "claude-code:paul-k": {week: 10}}\n'
    )
    from sessionorc import defs

    assert defs.init(paths.home())  # a tracked home, so the join's commits can be read
    async with LocalClient() as c:
        got = await c.call("login_account", login="api", account="paul-k")
        assert got["change"] == (
            'claude-code:api joined claude-code:paul-k (shown as "Paul"); '
            'claude-code:api\'s day reserve $5 is dropped: claude-code:paul-k (shown as "Paul") takes it nowhere, '
            'as it does not fit its billing; claude-code:paul-k (shown as "Paul") takes '
            "claude-code:api's week reserve 20 over its own 10"
        )
        assert settings_mod.read()["usage_gate"] == {"claude-code:paul-k": {"week": 20}}
        got = await c.call("login_account", login="grind", account="work")  # paul-k keeps paul and api: it stays
        assert got["change"] == "claude-code:grind joined claude-code:work"
        assert settings_mod.read()["usage_gate"] == {"claude-code:paul-k": {"week": 20}}
    import asyncio

    await asyncio.gather(*list(agent._bg))  # the move's push and commit, detached: done before the home is torn down

    # a join that moves a reserve is two commits: `logins.yml` as `logins: …`, then `settings.yml` on its own (§4.2b)
    joined = defs._git(paths.home(), "log", "--format=%s", "-2", "--", "logins.yml").stdout.splitlines()
    moved = defs._git(paths.home(), "log", "--format=%H %s", "--", "settings.yml").stdout.splitlines()
    assert [m.split(":")[0] for m in joined] == ["logins", "logins"]
    assert len(moved) == 2 and moved[0].split(" ", 1)[1].startswith("settings: ")  # init's first entry, the move
    files = defs._git(paths.home(), "show", "--format=", "--name-only", moved[0].split()[0]).stdout.split()
    assert files == ["settings.yml"]


async def test_a_logins_write_waits_its_turn_on_the_committer_s_lock(monkeypatch):
    """TD-2790, design §4.2b: `_login_write` makes its `logins:` commit under the home's one committer's lock, so a
    reserve's detached `settings:` commit never meets it on git's index lock (TD-2471). The two-commit test above
    fails only when that race happens to occur; this one fails on every run if the lock is dropped: while the lock is
    held the write does not begin, and the edit runs only with the lock taken."""
    import asyncio

    from sessionorc import agent as agent_mod

    ag = agent_mod.HostAgent.__new__(agent_mod.HostAgent)
    ag._defs_lock = asyncio.Lock()
    ag._tools_gen, ag._tools_kept = 0, {"tools": []}
    held = []
    monkeypatch.setattr(logins, "update", lambda edit: held.append(ag._defs_lock.locked()) or "a change")

    async with ag._defs_lock:  # a `settings:` commit in hand
        write = asyncio.create_task(ag._login_write(lambda d: "a change"))
        for _ in range(5):
            await asyncio.sleep(0)
        assert held == [] and not write.done()  # it waits for the lock
    assert await write == {"change": "a change"}
    assert held == [True]  # the edit and its commit ran under the lock
    assert ag._tools_gen == 1 and ag._tools_kept is None


@pytest.mark.integration
async def test_a_reserve_moves_commit_line_tells_the_account_left_by_its_label(agent):
    """TD-2465, the read at 3cd4b927: the account a join empties loses its `logins.yml` entry with the join, so the
    move's `settings:` line tells it by the label read before the join, as the reply's sentences do (§4.2b)."""
    import asyncio

    from conftest import park_ticks

    from sessionorc import defs, paths
    from sessionorc.client import LocalClient

    await park_ticks(agent)
    d = _data()
    d["logins"]["claude-code:api"]["label"] = "API key"
    logins.save(d, "fixture", paths.home())
    (paths.home() / "settings.yml").write_text('usage_gate: {"claude-code:api": {week: 20}}\n')
    assert defs.init(paths.home())
    async with LocalClient() as c:
        got = await c.call("login_account", login="api", account="paul-k")
    assert 'claude-code:api (shown as "API key")\'s week reserve 20' in got["change"]
    await asyncio.gather(*list(agent._bg))
    line = defs._git(paths.home(), "log", "--format=%s", "-1", "--", "settings.yml").stdout.strip()
    assert line == (
        'settings: usage_gate.claude-code:api (shown as "API key").week 20 → none; '
        'usage_gate.claude-code:paul-k (shown as "Paul").week none → 20'
    )


@pytest.mark.integration
async def test_a_tools_read_that_empties_an_account_moves_its_reserve(agent, monkeypatch, caplog):
    """TD-2692, design §4.2b *A login changes account*: a login signed in as someone else on a `tools` read joins the
    account its identity reads; the account it was alone under is emptied, and the home moves that account's reserve
    in its `settings.yml`, the move's words logged and `settings.yml` committed on its own, as a verb's join does."""
    import asyncio
    import logging

    from conftest import park_ticks
    from test_logins import _host, _Tool

    from sessionorc import defs, paths
    from sessionorc import settings as settings_mod

    await park_ticks(agent)
    home = paths.home()
    a, b = str(home / "a"), str(home / "b")
    by = {a: ({"match": "M", "plan": "Pro"}, True), b: ({"match": "X"}, True)}
    _host(monkeypatch, _Tool("t", home / "none", by))
    d = logins.empty()
    d["logins"]["t:a"] = {"folder": a, "account": "t:paul"}
    d["logins"]["t:b"] = {"folder": b, "account": "t:own"}
    logins.save(d, "fixture", home)
    (home / "settings.yml").write_text('usage_gate: {"t:own": {week: 20, day: "$5"}, "t:paul": {week: 10}}\n')
    assert defs.init(home)
    await agent._tools_reread()  # t:b reads its own account's match: nothing moves
    assert settings_mod.read()["usage_gate"] == {"t:own": {"week": 20, "day": "$5"}, "t:paul": {"week": 10}}
    by[b] = by[a]  # signed in as someone else
    with caplog.at_level(logging.INFO, logger="shiftlead.agent"):
        await agent._tools_reread()
    assert logins.load(home)["logins"]["t:b"]["account"] == "t:paul"
    assert settings_mod.read()["usage_gate"] == {"t:paul": {"week": 20}}
    said = [r.getMessage() for r in caplog.records if "on a tools read" in r.getMessage()]
    assert said == [
        "t:b joined t:paul on a tools read: t:own's day reserve $5 is dropped: t:paul takes it nowhere, as it does "
        "not fit its billing; t:paul takes t:own's week reserve 20 over its own 10"
    ]
    await asyncio.gather(*list(agent._bg))  # the move's push and commit, detached
    moved = defs._git(home, "log", "--format=%H %s", "--", "settings.yml").stdout.splitlines()
    assert moved[0].split(" ", 1)[1].startswith("settings: ")
    files = defs._git(home, "show", "--format=", "--name-only", moved[0].split()[0]).stdout.split()
    assert files == ["settings.yml"]


def test_a_records_login_key_and_its_forgotten_login():
    """TD-2288, design §4.9e *A record's `profile`*: a record's login key is its `login`, else its `profile`, else
    `default`, taken whole where it holds a `:` and else prefixed with its adapter; a bare `default` (no `login` or
    `profile`) is forgotten where any tool's `default` is, and counted by a Forget of any tool's `default`."""
    assert logins.record_key("claude-code", "claude-code:grind", "x") == "claude-code:grind"
    assert logins.record_key("claude-code", None, "grind") == "claude-code:grind"
    assert logins.record_key("gemini", None, "claude-code:x") == "claude-code:x"  # a shared name is its key
    assert logins.record_key("gemini", None, "") == "gemini:default"
    d = logins.empty()
    d["logins"]["gemini:x"] = {"folder": "/h"}
    d["forgotten"]["claude-code:x"] = {"folder": "/h/.claude-x"}
    assert logins.forgotten_login(d, "claude-code", None, "claude-code:x") == "claude-code:x"
    assert logins.forgotten_login(d, "gemini", None, "claude-code:x") == "claude-code:x"
    assert logins.forgotten_login(d, "gemini", None, "gemini:x") is None  # the live one of the shared name
    assert logins.forgotten_login(d, "gemini", None, "x") is None
    assert logins.forgotten_login(d, "gemini", None, "") is None  # no `default` forgotten
    assert logins.forgotten_login(None, "gemini", None, "") is None  # not switched
    d["forgotten"]["claude-code:default"] = {"folder": "/h/.claude"}
    assert logins.forgotten_login(d, "gemini", None, "") == "claude-code:default"  # withheld by name across tools
    assert logins.forgotten_login(d, "gemini", None, "default") is None  # gemini's own named `default` is not it
    assert logins.counts_for("claude-code:x", "gemini", None, "claude-code:x")
    assert not logins.counts_for("claude-code:x", "gemini", None, "x")
    assert logins.counts_for("claude-code:default", "gemini", None, "")
    assert not logins.counts_for("claude-code:grind", "claude-code", None, "")


def test_forget_prints_the_ended_sessions_that_read_nothing(monkeypatch, capsys):
    """TD-2288: `ao login forget` prints the reply's `ended_records` after its change, one and many in their own
    words, nothing at none."""
    from shiftlead import cli

    p = cli.build_parser()
    for n, said in ((0, None), (1, "1 ended session ran on this login: it reads"), (3, "3 ended sessions ran")):
        monkeypatch.setattr(
            cli, "call_sync", lambda m, n=n, **k: {"change": "claude-code:api forgotten", "ended_records": n}
        )
        a = p.parse_args(["login", "forget", "api"])
        assert a.fn(a) == 0
        out = capsys.readouterr().out
        assert out.startswith("claude-code:api forgotten")
        assert (said in out) if said else "ended session" not in out


@pytest.mark.integration
async def test_forget_and_the_tools_read_count_the_logins_ended_records(agent):
    """TD-2288, design §4.9e: the host agent counts its ended records (exited and closed) whose login key is the
    login's, afresh on each Tools read and in Forget's reply; a live record, a shell and another login's are not."""
    from conftest import park_ticks

    from sessionorc import paths
    from sessionorc.client import LocalClient
    from sessionorc.models import Session

    await park_ticks(agent)
    logins.save(_data(), "fixture", paths.home())
    rows = [
        ("a", "claude-code", "exited", {"profile": "grind"}),
        ("b", "claude-code", "closed", {"login": "claude-code:grind"}),
        ("c", "claude-code", "idle", {"profile": "api"}),  # live, on another login
        ("d", "gemini", "exited", {"profile": "grind"}),  # another tool's key
        ("e", "claude-code", "exited", {"profile": "api"}),
        ("f", "shell", "exited", {}),
    ]
    for name, adapter, state, kw in rows:
        s = Session(id=f"ao-x-{name}", name=name, kind="interactive", adapter=adapter, dir="/w")
        s.state, s.host = state, agent.host
        for k, v in kw.items():
            setattr(s, k, v)
        agent.sessions[s.id] = s
    kept = {"switched": True, "tools": [{"adapter": "claude-code", "accounts": [], "logins": [{"name": "grind"}]}]}
    assert (await agent._tools_gauges(kept))["tools"][0]["logins"][0]["ended_records"] == 2
    assert "ended_records" not in kept["tools"][0]["logins"][0]  # the kept read is never written
    async with LocalClient() as c:
        got = await c.call("login_forget", login="grind")
    assert got == {"change": "claude-code:grind forgotten", "ended_records": 2}


@pytest.mark.integration
async def test_a_defaults_forget_is_held_by_a_bare_live_record_and_counts_no_shell(agent):
    """TD-2327, design §4.9e *A record's `profile`*: a record with no `login` or `profile` is on its tool's
    `default`, so a live one holds Forget of that `default` (TD-2320); and Forget of a `default` counts the ended agent
    records with no `login` or `profile`, never a shell's, which has no agent and reads no transcript."""
    from conftest import park_ticks

    from sessionorc import paths
    from sessionorc.client import AgentError, LocalClient
    from sessionorc.models import Session

    await park_ticks(agent)
    d = _data()
    d["logins"]["claude-code:default"] = {"folder": "/h/.claude-default"}
    logins.save(d, "fixture", paths.home())
    rows = [
        ("live", "claude-code", "idle", {}),  # bare and live: on claude-code:default
        ("ended", "claude-code", "exited", {}),  # bare and ended: counted
        ("sh", "shell", "exited", {}),  # a bare shell: never counted
        ("grind", "claude-code", "closed", {"profile": "grind"}),  # another login's
    ]
    for name, adapter, state, kw in rows:
        s = Session(id=f"ao-x-{name}", name=name, kind="interactive", adapter=adapter, dir="/w")
        s.state, s.host = state, agent.host
        for k, v in kw.items():
            setattr(s, k, v)
        agent.sessions[s.id] = s
    async with LocalClient() as c:
        with pytest.raises(AgentError, match="claude-code:default cannot be forgotten while ao-x-live use it"):
            await c.call("login_forget", login="claude-code:default")
        agent.sessions["ao-x-live"].state = "exited"
        got = await c.call("login_forget", login="claude-code:default")
    assert got == {"change": "claude-code:default forgotten", "ended_records": 2}  # live and ended, not the shell
