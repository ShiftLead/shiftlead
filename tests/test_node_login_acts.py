"""A node's logins changed from the home (design §4.2b *A change is sent to the node*, TD-2768): the eight acts across
the link, what the home refuses before one crosses, the page's controls in a node's part, and the CLI's `--host`."""

from __future__ import annotations

import asyncio
import inspect

import pytest
from conftest import park_ticks, wait_for
from fixture_tools_tree import read as tree_read
from test_link import home, node_agent, shut_the_lid  # noqa: F401 — `home` is a fixture
from test_logins import _host, _Tool

from sessionorc import agent_common, agent_nodetools, containers, logins, mail, paths
from sessionorc.agent import HostAgent
from sessionorc.agent_common import DIGEST_ACTS, DIGEST_TIMEOUT, HOST_ADDRESSED, LOGIN_ACTS, NODE_ACTS, RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session

LK = "t:grind"
EIGHT = sorted(LOGIN_ACTS)


class _Home(_Tool):
    """`_Tool` with the folder half of an adapter: where a new login goes, and what is a home."""

    implements = _Tool.implements | {"is_home", "new_home", "make_home"}

    def is_home(self, folder):
        return (folder / "home").exists()

    def new_home(self, name):
        return self._default.parent / f"{self.name}-{name}"

    def make_home(self, folder):
        folder.mkdir(parents=True)
        (folder / "home").touch()


def test_the_eight_are_one_list_the_persons_addressed_by_host_and_waited_for_as_a_full_read():
    assert len(LOGIN_ACTS) == 8 and set(LOGIN_ACTS) <= mail.PERSON_ONLY
    assert set(LOGIN_ACTS) <= NODE_ACTS and set(LOGIN_ACTS) <= HOST_ADDRESSED and set(LOGIN_ACTS) <= DIGEST_ACTS
    for name in EIGHT:  # else `_drop_unknown` takes it before the routing reads it, and the act runs at the home
        assert "host" in inspect.signature(getattr(HostAgent, f"rpc_{name}")).parameters, name


async def test_each_act_from_the_home_changes_the_nodes_logins_and_is_reported_before_the_reply(  # noqa: C901 — TD-3730
    home,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The entry's *Done when* over a real link: each verb changes the node's `logins.yml` and the home holds the new
    report when it answers; a session is refused at the home; a stale version by the node; a listed login's Forget by
    the home, naming the team; and with the link down each is refused."""
    (home.dir / "settings.yml").write_text(f"teams: {{cm: {{repo: cm, host: laptop, logins: ['{LK}']}}}}\n")
    folder = str(tmp_path / "grind")
    tool = _Home("t", tmp_path / "none", {folder: ({"match": "M", "plan": "Pro"}, True)})

    async def ask(method, caller=None, **kw):
        async with LocalClient(sock=home.dir / "agent.sock", caller=caller) as c:
            return await c.call(method, host="laptop", **kw)

    async def drawn(name="grind"):
        got = await ask("tools")
        return next((lg for lg in got["tools"][0]["logins"] if lg["name"] == name), None)

    monkeypatch.setattr(agent_nodetools, "NODE_POLL", 3600.0)  # no pass brings a report: only the act itself does
    _host(monkeypatch, tool)
    async with node_agent(tmp_path, monkeypatch, home.dial_command()) as node:
        data = logins.empty()
        data["logins"][LK] = {"folder": folder, "account": "t:paul"}
        logins.save(data, "the window", paths.home())
        assert await wait_for(node.home_reachable, timeout=10.0, step=0.05), node.home_link

        async def reported():
            return (await ask("tools")).get("switched")

        for _ in range(200):
            if await reported():
                break
            await asyncio.sleep(0.05)
        assert (first := await drawn())["state"] == "signed_in"

        def held():
            return logins.load(paths.home())

        wrote = []
        monkeypatch.setattr(node, "_login_write", lambda edit, real=node._login_write: wrote.append(1) or real(edit))
        for name in EIGHT:  # a session's call never crosses
            with pytest.raises(AgentError, match="a person's own act"):
                await ask(name, caller="ao-x-w")
        assert wrote == []

        got = await ask("login_label", login="grind", label="night", version=first["version"])
        assert got["change"] == "t:grind labelled 'night'" and held()["logins"][LK]["label"] == "night"
        assert (await drawn())["label"] == "night"
        with pytest.raises(AgentError, match="changed since this page read it — reload"):
            await ask("login_note", login=LK, text="x", version=first["version"])
        await ask("login_note", login=LK, text="a note", version=(await drawn())["version"])
        await ask("login_set", login=LK, key="pin", value="small")
        lg = await drawn()
        assert (lg["note"], lg["pin"]) == ("a note", "small") and held()["logins"][LK]["pin"] == "small"
        await ask("account_label", key="t:paul", label="Paul's")
        assert (await ask("tools"))["tools"][0]["accounts"][0]["label"] == "Paul's"
        await ask("login_account", login=LK, account="other")
        assert (await drawn())["account"] == held()["logins"][LK]["account"] == "t:other"

        for ref in (LK, "grind"):  # a bare name is the report's login of that name
            with pytest.raises(AgentError, match=f"{ref} cannot be forgotten while team cm use it"):
                await ask("login_forget", login=ref)
        assert LK in held()["logins"]
        got = await ask("login_add", tool="t", name="spare")
        assert "shell" not in got and got["sign_in"] == "ao login shell spare"
        assert not [p for p in await asyncio.to_thread(node.tmux.list_panes) if "tools" in str(p)]
        assert (await drawn("spare"))["state"] == "not_signed_in"
        assert held()["logins"]["t:spare"]["folder"] == str(tmp_path / "t-spare")
        await ask("login_forget", login="spare")
        assert await drawn("spare") is None and "t:spare" in held()["forgotten"]

        tool.tool_version = lambda env: "2.0"  # only a full read sees it
        got = await ask("tools_check")
        assert got["tools"][0]["version"] == "2.0" and got["host"] == "laptop" and got["link"]["up"] is True
        assert got["tools"][0]["logins"][0]["lists"]["teams"] == [{"name": "cm", "label": None}]

        async with LocalClient() as c:  # on the node itself: its own name is ignored, another's refused
            await c.call("login_note", login=LK, text="here", host="laptop")
            with pytest.raises(AgentError, match="laptop is a node of kmaster: it changes its own logins alone"):
                await c.call("login_note", login=LK, text="there", host="desk")
        assert held()["logins"][LK]["note"] == "here"

        shut_the_lid(node, monkeypatch)
        for _ in range(200):
            if not (await ask("tools"))["link"]["up"]:
                break
            await asyncio.sleep(0.05)
        for name in EIGHT:
            kw = {"login": "other"} if name == "login_forget" else {}
            with pytest.raises(AgentError, match="unreachable since .* refused, not queued"):
                await ask(name, **kw)


async def test_a_read_that_joined_is_read_again_before_the_reply(agent, tmp_path, monkeypatch):
    """A pass that wrote a join carries the joined login as it was before the write (§4.2b *The report*): the wait ends
    only once the read after it is told."""
    await park_ticks(agent)
    told, joined = [], asyncio.Event()
    agent.mode = "node"

    async def read(say=True):
        await asyncio.sleep(0)
        agent._tools_kept = {"tools": [], "n": len(told)}
        agent._node_read_kept(False)

    async def tell():
        await asyncio.sleep(0.01)
        told.append(joined.is_set())

    monkeypatch.setattr(agent, "_tools_read_held", read)
    monkeypatch.setattr(agent, "_tools_tell", tell)
    try:
        agent._node_read_kept(True)
        joined.set()
        assert told == []
        await agent._node_report_settled()
        assert told == [True]
    finally:
        agent.mode = "home"


@pytest.fixture
async def desk(agent, monkeypatch):
    """The fixture agent as a home that knows `laptop`, what it routes kept rather than sent."""
    await park_ticks(agent)
    agent.sent = []

    async def route(method, params, caller, host):
        agent.sent.append((method, params, host))
        return {"change": "x", "login": "t:x"}

    monkeypatch.setattr(agent, "_route_act", route)
    monkeypatch.setattr(agent, "_registered_node", lambda h: h == "laptop")
    agent.links["laptop"] = {"up": True, "since": "x", "why": "linked", "switched": True}
    return agent


def _hold(agent, **report):
    agent._node_tools["laptop"] = {"passed_at": "2026-12-12T00:00:00Z", **report}


async def test_with_no_report_held_the_eight_are_refused_in_words(desk):
    async def words():
        out = set()
        for name in EIGHT:
            with pytest.raises(RpcError) as e:
                await desk._route_login_act(name, {"host": "laptop", "login": "x"}, None, "laptop")
            out.add(str(e.value))
        return out

    assert await words() == {"laptop has not reported its logins"}
    desk.links["laptop"]["switched"] = False
    assert await words() == {"laptop is not switched"}
    _hold(desk, too_large=True)
    assert await words() == {"laptop's read is too large to report"}
    assert desk.sent == []
    with pytest.raises(RpcError, match="unknown host other"):
        await desk._route_login_act("tools_check", {"host": "other"}, None, "other")


async def test_forget_is_refused_for_a_built_in_set_and_the_director_on_that_node(desk):
    from sessionorc import settings as settings_mod

    _hold(desk, read={"tools": [{"adapter": "t", "accounts": [], "logins": [{"name": "free"}, {"name": "dir"}]}]})
    doc = {"teams": {"cm": {"repo": "cm", "host": "laptop", "logins": []}}, "repos": {"cm": {"builtins": "night"}},
           "builtins": {"night": {"logins": ["t:set"]}}}  # fmt: skip
    settings_mod.save(doc)
    director = Session(id="ao-d", name="d", kind="interactive", dir="/", adapter="t", host="laptop")
    director.seat, director.login_list = {"trigger": "prompt"}, ["t:dir"]
    desk.remote["laptop"] = {"ao-d": director}

    async def forget(login):
        return await desk._route_login_act("login_forget", {"host": "laptop", "login": login}, None, "laptop")

    for login, who in (("t:set", "built-in set night"), ("set", "built-in set night"), ("dir", "the director")):
        with pytest.raises(RpcError, match=f"{login} cannot be forgotten while {who} use it"):
            await forget(login)  # `set` is in no card: its tool is not found there, and the list still names it
    assert desk.sent == []
    await forget("free")
    assert [m for m, _, _ in desk.sent] == ["login_forget"]
    settings_mod.settings_file().write_text("teams: [")
    with pytest.raises(RpcError, match="settings.yml cannot be read"):
        await forget("free")


async def test_a_container_nodes_new_login_is_made_under_shiftlead(desk, tmp_path, monkeypatch):
    """With no folder the home names it, since only `/shiftlead` outlives a rebuild; a machine node picks its own."""
    _hold(desk, read={"tools": []})

    async def add(**kw):
        await desk._route_login_act("login_add", {"host": "laptop", "tool": "t", **kw}, None, "laptop")
        return desk.sent[-1][1]

    assert "path" not in await add(name="x") and desk.sent[-1][1]["shell"] is False
    monkeypatch.setattr(containers, "container_nodes", lambda: {"laptop": object()})
    assert (sent := await add(name="x", shell=True))["path"] == "/shiftlead/profiles/x" and sent["shell"] is False
    assert (await add(name="x", path="/srv/x"))["path"] == "/srv/x"
    for name in ("../x", ""):
        assert "path" not in await add(name=name)  # the node refuses the name
    # and what is sent is made there, its entry naming the folder
    monkeypatch.setattr(containers, "INSIDE_PROFILES", str(tmp_path / "profiles"))
    _host(monkeypatch, _Home("t", tmp_path / "none", {}))
    logins.save(logins.empty(), "fixture", paths.home())
    sent = await add(name="x")
    got = await desk.rpc_login_add(**{k: v for k, v in sent.items() if k != "host"})
    assert got["login"] == "t:x" and "shell" not in got
    assert logins.load(paths.home())["logins"]["t:x"]["folder"] == str(tmp_path / "profiles" / "x")
    assert (tmp_path / "profiles" / "x").is_dir()


async def test_the_link_waits_for_a_full_read(agent):
    """By the method's name, as `disk`: past ACT_TIMEOUT, and a timeout's verdict is unknown."""
    asked = []

    class Mux:
        async def request(self, method, timeout=None, **params):
            asked.append(timeout)
            raise TimeoutError

    agent._link_muxes["laptop"] = Mux()
    with pytest.raises(RpcError, match="laptop did not answer login_set within 300 s: its verdict is unknown"):
        await agent._route_act("login_set", {"host": "laptop"}, None, "laptop")
    assert asked == [DIGEST_TIMEOUT] and agent_common.ACT_TIMEOUT < DIGEST_TIMEOUT
    agent._link_muxes.clear()


# -- the page and the verbs -----------------------------------------------------------------------


def test_the_page_sends_each_press_in_a_nodes_part_with_its_host(monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead import feedback
    from shiftlead.ui import app as app_mod

    asked = []

    async def call(method, **params):
        if method in LOGIN_ACTS:
            asked.append((method, params))
        return {"login": "t:x"}

    monkeypatch.setattr(app_mod, "agent_call", call)
    at = {"host": "box", "_timeout": feedback.WAIT}
    body = {"login": "t:x", "host": "box", "version": "v"}
    with TestClient(app_mod.create_app()) as c:
        asked.clear()
        for path, sent in (
            ("check", {"host": "box"}),
            ("login/label", {**body, "label": "L"}),
            ("login/note", {**body, "text": "N"}),
            ("login/account", {**body, "account": "t:p"}),
            ("login/settings", {**body, "changes": {"pin": "opus", "permission_wait": "5"}}),
            ("login/forget", body),
            ("account/label", {"key": "t:p", "label": "L", "host": "box"}),
            ("add", {"tool": "t", "name": "x", "billing": "metered", "host": "box"}),
        ):
            assert c.post(f"/api/tools/{path}", json=sent).status_code == 200, path
        assert {m for m, _ in asked} == set(LOGIN_ACTS)
        assert all({k: p.get(k) for k in at} == at for _, p in asked), asked
        sets = [p.get("version") for m, p in asked if m == "login_set"]
        assert sets == ["v", None, None]  # the form's first write alone, then Add's billing
        asked.clear()
        c.post("/api/tools/check", json={})
        assert asked == [("tools_check", {})]  # the home's own part: its wait is today's


def test_the_verbs_take_host_and_add_refuses_attach_there(monkeypatch, capsys):
    from shiftlead import cli, feedback

    asked, reply = [], {"change": "done", "login": "t:x", "sign_in": "ao login shell x"}
    monkeypatch.setattr(cli, "call_sync", lambda m, **k: asked.append((m, k)) or reply)
    p = cli.build_parser()
    at = {"host": "box", "_timeout": feedback.WAIT}

    def run(*argv):
        a = p.parse_args(argv)
        return a.fn(a), capsys.readouterr()

    for argv in (
        ("login", "label", "x", "L"), ("login", "account", "x", "t:p"), ("login", "set", "x", "pin", "opus"),
        ("login", "note", "x", "words"), ("login", "forget", "x"), ("login", "add", "t", "--name", "x"),
        ("account", "label", "t:p", "L"),
    ):  # fmt: skip
        assert run(*argv, "--host", "box")[0] == 0
        assert {k: asked[-1][1].get(k) for k in at} == at, argv
        run(*argv)
        assert "host" not in asked[-1][1] and "_timeout" not in asked[-1][1], argv
    assert "sign in inside box: ao login shell x" in run("login", "add", "t", "--name", "x", "--host", "box")[1].out
    n = len(asked)
    code, out = run("login", "add", "t", "--name", "x", "--host", "box", "--attach")
    assert code == 2 and "opens no tools shell" in out.err and len(asked) == n
    with pytest.raises(SystemExit):
        p.parse_args(["login", "shell", "x", "--host", "box"])
    reply = {**tree_read(), "host": "box", "passed_at": "2026-12-04T00:00:00Z", "link": {"up": True}}
    for argv in (("tools", "check", "--host", "box"), ("tools", "--host", "box", "check")):
        code, out = run(*argv)
        assert code == 0 and asked[-1] == ("tools_check", at) and out.out.startswith("Tools on box  (reported ")
