"""A container node (design §4.4a "A container node", TD-057 step 3c.2): the generated definition,
`ao host up` driven through the subprocess seam with a fake `devcontainer`/`docker`, the
refusals by name, `forget`'s edit of hosts.yml, and the promote's wheel. Docker is not in
`pdm run test`: the live check is on kmaster, by hand."""

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
import yaml
from conftest import wait_for_sync

from sessionorc import containers, identity, logins, paths
from sessionorc.client import LocalClient
from sessionorc.containers import ContainerError, ContainerNode, Runner
from sessionorc.store import HostStore

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _writable_after(tmp_path):
    """Every directory under the test's `tmp_path` is writable again at teardown, pass or fail (TD-1384): a test
    here leaves trees read-only as the launcher does (`0o555`), and a directory left so makes pytest's base-temp
    cleanup fail into a `garbage-*` directory, which a person's `rm -rf` cannot remove either."""
    yield

    def restore(d: Path) -> None:  # made writable before it is listed, so a `0o000` one is walked too
        if d.is_symlink() or not d.is_dir():
            return
        if not os.access(d, os.R_OK | os.W_OK | os.X_OK):
            os.chmod(d, 0o755)
        for child in d.iterdir():
            restore(child)

    restore(tmp_path)


# contractmatch's `.devcontainer/devcontainer.json`, in shape: a build with relative paths, a remote
# user, the person's two bind mounts under /mounted (one carrying their credentials), VS Code
# customizations, ports, a lifecycle command that assumes a mount's path exists.
CONTRACTMATCH = """{
  "name": "contractmatch dev",
  "postCreateCommand": "sh setup_scripts/postCreate.sh",   // runs `mkdir -p /mounted/dev/...` under set -e
  "build": {
    "dockerfile": "Dockerfile",
    "target": "development",
    "context": "..",
  },
  "remoteUser": "developer",
  "mounts": [
    {"type": "bind", "source": "${localEnv:HOME}${localEnv:USERPROFILE}/dev", "target": "/mounted/dev"},
    {"type": "bind", "source": "${localEnv:HOME}/stuff_for_containers_home",
     "target": "/mounted/stuff_for_containers_home"},
  ],
  "customizations": {"vscode": {"extensions": ["ms-python.python"],
                                "settings": {"dart.flutterRunAdditionalArgs": ["--no-sandbox"]}}},
  "containerEnv": {"MODAL_TOKEN": "the person's"},
  "portsAttributes": {"8080": {"label": "ContractMatch Dev", "onAutoForward": "notify"}},
  "forwardPorts": [8080]
}
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "shiftlead-home"
    h.mkdir()
    monkeypatch.setenv("SHIFTLEAD_HOME", str(h))
    checkout = tmp_path / "contractmatch"
    (checkout / ".devcontainer").mkdir(parents=True)
    (checkout / ".devcontainer" / "devcontainer.json").write_text(CONTRACTMATCH)
    (checkout / ".devcontainer" / "Dockerfile").write_text("FROM python:3.12-slim\n")
    (h / "hosts.yml").write_text(
        "local:\n  name: kmaster\n"
        "nodes:\n"
        "  laptop: {volatile: true}   # a machine\n"
        "  contractmatch:\n"
        f"    container: {{devcontainer: {checkout}}}\n"
        "    person: true\n"
    )
    (h / "profiles.yml").write_text(
        "default: default\nprofiles:\n"
        "  default: {adapter: claude-code, account: paul}\n"
        "  grind: {adapter: claude-code, account: paul, model: opus, config_dir: ~/.claude-grind}\n"
    )
    (h / "wheels").mkdir()
    (h / "wheels" / "shiftlead-0.0.1-py3-none-any.whl").write_bytes(b"wheel")
    return h


# -- the generated definition --------------------------------------------------------------------------


def test_the_base_is_the_repos_image_and_nothing_of_the_persons(home, tmp_path):
    n = containers.node("contractmatch")
    base = containers.write_base(n)
    checkout = tmp_path / "contractmatch"
    # the image, with its build paths re-anchored — the generated file no longer sits beside them
    assert base["build"]["dockerfile"] == str(checkout / ".devcontainer" / "Dockerfile")
    assert base["build"]["context"] == str(checkout) and base["build"]["target"] == "development"
    assert base["name"] == "shiftlead node contractmatch (base)"
    # nothing else: not the mounts (credentials), not the customizations, not the env, not the ports
    assert set(base) == {"build", "name"}
    assert containers.read_definition(n.base_config) == base
    assert n.base_image == "shiftlead-node-contractmatch-base"


def test_the_node_is_the_repos_with_the_persons_parts_out_and_shiftleads_in(home, tmp_path):
    n = containers.node("contractmatch")
    out = containers.write_node(n, "developer")
    checkout = tmp_path / "contractmatch"
    # kept: the user, the lifecycle command, the ports
    assert out["remoteUser"] == "developer" and out["postCreateCommand"].startswith("sh setup_scripts")
    assert out["forwardPorts"] == [8080] and out["portsAttributes"]["8080"]["label"] == "ContractMatch Dev"
    # the image keys replaced by the generated Dockerfile on the built base
    assert out["build"] == {"dockerfile": str(n.config_dir / "Dockerfile"), "context": str(n.config_dir)}
    assert "image" not in out and "features" not in out
    # dropped: the person's mounts, customizations and containerEnv
    assert "customizations" not in out and "containerEnv" not in out
    assert not any("stuff_for_containers_home" in m and "bind" in m for m in out["mounts"])
    # each dropped mount stood in by an empty tmpfs at its target, so postCreate's mkdir under it lives
    assert "type=tmpfs,target=/mounted/dev" in out["mounts"]
    assert "type=tmpfs,target=/mounted/stuff_for_containers_home" in out["mounts"]
    # shiftlead's two mounts, the checkout at the same path both sides, init, the name
    assert f"source={n.node_dir},target=/shiftlead,type=bind" in out["mounts"]
    assert f"source={n.link_dir},target=/shiftlead/link,type=bind" in out["mounts"]
    assert out["workspaceMount"] == f"source={checkout},target={checkout},type=bind"
    assert out["workspaceFolder"] == str(checkout)
    assert out["init"] is True and out["name"] == "shiftlead node contractmatch"
    # the Dockerfile: one stage on the base, tmux as root, the image's own user restored
    df = (n.config_dir / "Dockerfile").read_text()
    assert df.splitlines()[1] == "FROM shiftlead-node-contractmatch-base"
    assert "USER root" in df and df.rstrip().endswith("USER developer")
    assert "COPY install-tmux.sh" in df and "RUN sh /tmp/shiftlead-install-tmux.sh" in df
    install = n.config_dir / "install-tmux.sh"
    text = install.read_text()
    assert install.stat().st_mode & 0o111 and "apt-get" in text and "apk" in text and "dnf" in text
    assert containers.read_definition(n.config) == out
    # an image with no USER of its own gets no USER line back
    assert "USER" not in containers.dockerfile_text("x", "").split("USER root")[1]


def test_the_dockerfile_links_ao_onto_path_after_tmux_and_before_the_images_user():
    lines = containers.dockerfile_text(
        "x", "developer", [("/etc/gemini-cli/settings.json", "layer-0.json")]
    ).splitlines()
    link = (
        "RUN [ -e /usr/local/bin/ao ] || [ -L /usr/local/bin/ao ] || { install -d -o root -g root -m 0755"
        " /usr/local/bin && ln -s /shiftlead/venv/bin/ao /usr/local/bin/ao; }"
    )
    assert lines.count(link) == 1
    at = lines.index(link)
    tmux = lines.index("RUN sh /tmp/shiftlead-install-tmux.sh && rm -f /tmp/shiftlead-install-tmux.sh")
    assert tmux < at < lines.index("USER developer") and lines.index("USER root") < at
    # the target is the venv's, whatever INSIDE_VENV names
    assert f"ln -s {containers.INSIDE_VENV}/bin/ao " in link
    # agent-cadence's launcher by the same guarded rule, right after it (TD-1014)
    dc = (
        "RUN [ -e /usr/local/bin/agent-cadence ] || [ -L /usr/local/bin/agent-cadence ] || { install -d -o root -g root"
        " -m 0755 /usr/local/bin && ln -s /shiftlead/venv/bin/agent-cadence /usr/local/bin/agent-cadence; }"
    )
    assert lines.count(dc) == 1 and lines.index(dc) == at + 1


def test_the_repos_features_and_image_go_to_the_base_and_a_string_mount_is_understood(tmp_path):
    repo = {
        "image": "python:3.12",
        "features": {"ghcr.io/devcontainers/features/node:1": {}},
        "mounts": ["source=/x,target=/mounted/x,type=bind", {"type": "volume", "target": "/data"}, "nonsense"],
    }
    base = containers.generate_base(repo, name="n", repo_config_dir=Path("/c/.devcontainer"))
    assert base == {
        "image": "python:3.12",
        "features": {"ghcr.io/devcontainers/features/node:1": {}},
        "name": "shiftlead node n (base)",
    }
    out = containers.generate_node(
        repo,
        name="n",
        checkout=Path("/c"),
        config_dir=Path("/n/.devcontainer"),
        node_dir=Path("/n"),
        link_dir=Path("/l"),
    )
    assert out["mounts"][:2] == ["type=tmpfs,target=/mounted/x", "type=tmpfs,target=/data"]
    assert "image" not in out and "features" not in out and out["build"]["context"] == "/n/.devcontainer"


def test_comments_and_trailing_commas_go_and_strings_are_kept_whole():
    text = """{
  // a line comment
  "url": "https://x/y", /* a block
  comment */ "cmd": "echo /* not a comment */ , }",
  "esc": "a \\" quote // still a string",
  "list": [1, 2, ], "obj": {"a": 1, },
}"""
    doc = json.loads(containers._strip_jsonc(text))
    assert doc == {
        "url": "https://x/y",
        "cmd": "echo /* not a comment */ , }",
        "esc": 'a " quote // still a string',
        "list": [1, 2],
        "obj": {"a": 1},
    }


def test_a_missing_or_unparsable_definition_is_refused_by_name(home, tmp_path):
    n = ContainerNode("x", tmp_path / "nowhere")
    with pytest.raises(ContainerError, match="no devcontainer definition at"):
        containers.read_definition(n.repo_config)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ContainerError, match="does not parse"):
        containers.read_definition(bad)


def test_an_entry_without_a_container_block_is_not_a_container_node(home):
    assert set(containers.container_nodes()) == {"contractmatch"}
    with pytest.raises(ContainerError, match="laptop is not a container node"):
        containers.node("laptop")


# -- up and provisioning, through the seam -------------------------------------------------------------


class Fake(Runner):
    """A `devcontainer` and a `docker` that answer from a table, recording every call."""

    def __init__(self, **answers):
        super().__init__(log=lambda line: None)
        self.answers = {
            "python": "3 12\n",
            "id": f"{os.getuid()}\n",
            "tmux": "/usr/bin/tmux\n",
            "pid": "",
            "up": json.dumps({"outcome": "success", "containerId": "abc123def456", "remoteUser": "developer"}) + "\n",
            "build": json.dumps({"outcome": "success", "imageName": ["shiftlead-node-contractmatch-base"]}) + "\n",
            "user": "developer\n",
            "ps": "abc123def456\n",
            "inspect": "running\n",
            "name": "/shiftlead-node-cm\n",
            **answers,
        }
        self.cli = "/fake/devcontainer"

    def devcontainer(self):
        return self.cli

    def run(self, cmd, *, check=True, stream=False):  # noqa: C901 — TD-3730
        self.calls.append(list(cmd))
        text = " ".join(cmd)
        rc, out = 0, ""
        if cmd[0] == self.cli:
            out = self.answers[cmd[1]]  # "build" or "up"
            rc = 0 if '"success"' in out else 1
        elif cmd[:2] == ["docker", "ps"]:
            out = self.answers["ps"]
        elif cmd[:2] == ["docker", "inspect"] and "{{.Config.User}}" in cmd:
            out = self.answers["user"]
        elif cmd[:2] == ["docker", "inspect"] and "{{.Name}}" in cmd:
            out = self.answers["name"]
        elif cmd[:2] == ["docker", "inspect"]:
            out = self.answers["inspect"]
        elif "sys.version_info" in text:
            out = self.answers["python"]
            rc = 1 if not out else 0
        elif cmd[-2:] == ["id", "-u"]:
            out = self.answers["id"]
        elif "command -v tmux" in text:
            out = self.answers["tmux"]
            rc = 0 if out else 1
        elif "agent.pid" in text:
            out = self.answers["pid"]
        elif "command -v gh" in text:
            rc = 1
        if check and rc != 0:
            raise ContainerError(f"{cmd[0]} failed ({rc})")
        return subprocess.CompletedProcess(cmd, rc, out, "")

    def execs(self, needle):
        return [c for c in self.calls if c[:2] == ["docker", "exec"] and needle in " ".join(c)]


class NoContainer(Fake):
    """No container carries the label until `devcontainer up` makes one."""

    def run(self, cmd, *, check=True, stream=False):
        if cmd[:2] == ["docker", "ps"] and not any(c[:2] == [self.cli, "up"] for c in self.calls):
            self.calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return super().run(cmd, check=check, stream=stream)


def test_a_container_that_exists_is_started_and_nothing_is_built(home):
    """TD-3539: after a reboot the container is `exited` and its base image may be gone; a build then copies the
    whole checkout to make an image `devcontainer up` never uses."""
    n = containers.node("contractmatch")
    containers.write_node(n, "developer")
    was = (n.config.read_text(), (n.config_dir / "Dockerfile").read_text())
    r = Fake(inspect="exited\n", build="", user="")  # a build would fail, as one on a full disk does
    containers.act(n, r, *containers.decide("exited", False, "")[:1], "")
    ours = [c for c in r.calls if c[0] == r.cli]
    assert [c[1] for c in ours] == ["up"]
    assert "--expect-existing-container" in ours[0] and "--remove-existing-container" not in ours[0]
    assert (n.config.read_text(), (n.config_dir / "Dockerfile").read_text()) == was
    assert r.execs("shiftlead-agent serve")


def test_a_docker_that_does_not_answer_is_not_read_as_no_container(home):
    n = containers.node("contractmatch")
    containers.write_node(n, "developer")

    class Down(Fake):
        def run(self, cmd, *, check=True, stream=False):
            if cmd[:2] == ["docker", "ps"]:
                self.calls.append(list(cmd))
                if check:
                    raise ContainerError("docker ps failed (1): Cannot connect to the Docker daemon")
                return subprocess.CompletedProcess(cmd, 1, "", "Cannot connect to the Docker daemon")
            return super().run(cmd, check=check, stream=stream)

    r = Down()
    with pytest.raises(ContainerError, match="docker ps failed"):
        containers.act(n, r, "up", "")
    assert not [c for c in r.calls if c[0] == r.cli]


def test_a_container_that_is_gone_is_built(home):
    n = containers.node("contractmatch")
    containers.write_node(n, "developer")
    r = NoContainer()
    containers.act(n, r, "up", "")
    ours = [c for c in r.calls if c[0] == r.cli]
    assert [c[1] for c in ours] == ["build", "up"] and "--expect-existing-container" not in ours[1]


@pytest.mark.parametrize("before", [False, pytest.param(True, marks=pytest.mark.first_shape)], ids=["after", "before"])
def test_host_up_brings_it_up_provisions_it_and_starts_the_agent(home, tmp_path, before):
    r = Fake()
    if not before:
        (home / "settings.yml").write_text("cut_over: '2026-11-26'\n")
    out = containers.host_up("contractmatch", r)
    n = containers.node("contractmatch")
    # after the cut-over the result says what it did to the node's logins: this home has none to give
    logins_said = out.pop("logins", None)
    assert logins_said == (None if before else {"added": [], "passed": []})
    assert out == {
        "node": "contractmatch",
        "container": "abc123def456",
        "user": "developer",
        "wheel": "shiftlead-0.0.1-py3-none-any.whl",
        "started": True,
        "restarted": False,
        "build": containers.home_build(),
        "pid": None,
    }
    # the base built from the repo's image definition and tagged; then `devcontainer up` on the
    # node's definition, keyed on our id label, never the repo's own
    build = r.calls[0]
    assert build[:2] == ["/fake/devcontainer", "build"] and "--no-cache" not in build
    assert build[build.index("--config") + 1] == str(n.base_config)
    assert build[build.index("--image-name") + 1] == "shiftlead-node-contractmatch-base"
    assert ["docker", "inspect", "-f", "{{.Config.User}}", "shiftlead-node-contractmatch-base"] in r.calls
    assert (n.config_dir / "Dockerfile").read_text().rstrip().endswith("USER developer")
    up = r.calls[2]
    assert up[:2] == ["/fake/devcontainer", "up"] and "--remove-existing-container" not in up
    assert (
        up[up.index("--config") + 1] == str(n.config)
        and up[up.index("--id-label") + 1] == "dev.shiftlead.node=contractmatch"
    )
    assert up[up.index("--workspace-folder") + 1] == str(tmp_path / "contractmatch")
    assert n.link_dir.is_dir() and (n.node_dir / "home").is_dir()
    # the wheel copied onto the volume, the venv made, the wheel installed — as the remote user
    assert (n.node_dir / "wheels" / "shiftlead-0.0.1-py3-none-any.whl").read_bytes() == b"wheel"
    venv = r.execs("python3 -m venv /shiftlead/venv")
    assert venv and venv[0][venv[0].index("-u") + 1] == "developer"
    assert r.execs("/shiftlead/venv/bin/pip install -q --upgrade /shiftlead/wheels/shiftlead-0.0.1-py3-none-any.whl")
    # and shiftlead itself replaced even at the same version: pip would otherwise keep the old code
    assert r.execs("pip install -q --force-reinstall --no-deps /shiftlead/wheels/shiftlead-0.0.1-py3-none-any.whl")
    # the node's own configuration: a node of this home, dialing the mounted socket
    hosts_yml = (n.node_dir / "home" / "hosts.yml").read_text()
    assert "home: kmaster" in hosts_yml and "name: contractmatch" in hosts_yml
    assert "socket: /shiftlead/link/link.sock" in hosts_yml
    if before:  # the profiles rewritten
        profiles = (n.node_dir / "home" / "profiles.yml").read_text()
        assert "config_dir: /shiftlead/profiles/grind" in profiles
        assert "config_dir: /shiftlead/profiles/default" in profiles
        assert "~/.claude-grind" not in profiles and "default: default" in profiles
    assert (n.node_dir / "profiles").is_dir()
    # the agent started detached, with a pidfile and its log under the node's home, SHIFTLEAD_HOME set
    start = r.execs("shiftlead-agent serve")
    assert len(start) == 1 and "-d" in start[0] and "SHIFTLEAD_HOME=/shiftlead/home" in start[0]
    assert "echo $$ > /shiftlead/home/agent.pid" in start[0][-1] and ">> /shiftlead/home/agent.log" in start[0][-1]
    assert "--env-file" not in start[0]  # no env file written: nothing to read in


def test_host_up_is_idempotent_and_an_env_file_reaches_the_agent(home):
    n = containers.node("contractmatch")
    n.node_dir.mkdir(parents=True)
    n.env_file.write_text("GH_TOKEN=ghp_x\nGIT_AUTHOR_NAME=grinder\n")
    ours = containers.home_build()
    (n.node_dir / "home").mkdir(parents=True, exist_ok=True)
    (n.node_dir / "home" / "agent.build").write_text(ours + "\n")  # what the running agent was started on
    r = Fake(pid="4242\n")
    out = containers.host_up("contractmatch", r)
    assert out["started"] is False and out["restarted"] is False and out["pid"] == 4242 and out["build"] == ours
    assert "grep -q shiftlead-agent /proc/$p/cmdline" in r.execs("agent.pid")[0][-1]  # alive *and* the agent
    assert not r.execs("shiftlead-agent serve")  # a live pid behind the pidfile, on this build: not started twice
    assert r.execs("command -v gh")[0][r.execs("command -v gh")[0].index("--env-file") + 1] == str(n.env_file)
    (n.node_dir / "home").mkdir(parents=True, exist_ok=True)
    (n.node_dir / "home" / "agent.pid").write_text("4242\n")
    r2 = Fake()
    containers.host_up("contractmatch", r2, rebuild=True)
    assert not (n.node_dir / "home" / "agent.pid").exists()  # the old container's pid is not the new one's
    assert "--no-cache" in r2.calls[0] and "--expect-existing-container" not in r2.calls[2]
    up = r2.calls[2]
    assert "--remove-existing-container" in up and "--build-no-cache" in up
    start = r2.execs("shiftlead-agent serve")
    assert start and "--env-file" in start[0]


CUT_OVER = """cut_over: '2026-11-26'
teams:
  cm-grind: {repo: contractmatch, host: contractmatch, flow: build, logins: [claude-code:grind, claude-code:spare,
    claude-code:clash, claude-code:gone, gemini:absent]}
  home-team: {repo: shiftlead, host: kmaster, flow: build, logins: [claude-code:homeonly]}
  old-shape: {host: contractmatch, logins: [claude-code:unswitched]}
builtins: {default: {logins: [claude-code:seat, claude-code:grind]}, other: {logins: [claude-code:homeonly]}}
repos: {shiftlead: {builtins: other}}
"""
HOME_LOGINS = """logins:
  claude-code:grind: {folder: /h/grind, account: acct-1, billing: metered, label: the home's own words}
  claude-code:spare: {folder: /h/spare}
  claude-code:clash: {folder: /h/clash}
  claude-code:gone: {folder: /h/gone}
  claude-code:seat: {folder: /h/seat, account: acct-2}
  claude-code:homeonly: {folder: /h/homeonly}
accounts: {}
forgotten: {}
"""


def test_after_the_cut_over_host_up_adds_the_logins_a_nodes_lists_name_and_touches_none_it_has(home):
    """TD-2070, design §4.9e *A container node's `logins.yml`*, §4.2b *On a node*: after the cut-over `ao host up`
    writes no profile; it adds each login a switched team on the node lists, and the built-in set of that team's repo,
    that the node lacks, under the home's key with its account and billing and a folder under `/shiftlead/profiles/`,
    not signed in; it keeps what the node has, and passes over a name another tool's login there has (live or
    forgotten), a key forgotten there, and a login the home does not hold, saying so."""
    (home / "settings.yml").write_text(CUT_OVER)
    (home / "logins.yml").write_text(HOME_LOGINS)
    n = containers.node("contractmatch")
    node_home = n.node_dir / "home"
    node_home.mkdir(parents=True)
    (node_home / "logins.yml").write_text(
        "logins:\n  claude-code:spare: {folder: /shiftlead/profiles/spare, label: mine}\n"
        "  gemini:clash: {folder: /shiftlead/profiles/clash}\n"
        "accounts: {}\nforgotten:\n  claude-code:gone: {folder: /shiftlead/profiles/gone}\n"
    )
    out = containers.host_up("contractmatch", Fake())
    assert out["logins"]["added"] == ["claude-code:grind", "claude-code:seat"]
    assert out["logins"]["passed"] == [
        "clash is gemini:clash's name on this node: a login's name is unique on its host, so list another login for "
        "the team",
        "claude-code:gone is forgotten on contractmatch: take it back there to use it",
        "gemini:absent is no login of kmaster: nothing to copy to contractmatch",
    ]
    got = logins.load(node_home)
    assert got["logins"]["claude-code:grind"] == {
        "folder": "/shiftlead/profiles/grind",
        "account": "acct-1",
        "billing": "metered",
    }, "the account key and billing copied, nothing else of the home's"
    assert got["logins"]["claude-code:seat"] == {"folder": "/shiftlead/profiles/seat", "account": "acct-2"}
    assert got["logins"]["claude-code:spare"] == {"folder": "/shiftlead/profiles/spare", "label": "mine"}, "kept"
    assert "claude-code:homeonly" not in got["logins"] and "claude-code:unswitched" not in got["logins"]
    assert not (node_home / "profiles.yml").exists(), "no profile is written after the cut-over"
    assert (node_home / "logins.yml").stat().st_mode & 0o777 == 0o644, "the container's user reads it"
    again = containers.host_up("contractmatch", Fake())
    assert again["logins"]["added"] == [] and logins.load(node_home) == got, "re-provisioning adds only the missing"


def test_after_the_cut_over_a_node_with_no_logins_file_is_given_one(home):
    n = containers.node("contractmatch")
    (home / "settings.yml").write_text(CUT_OVER)
    (home / "logins.yml").write_text(HOME_LOGINS)
    out = containers.host_up("contractmatch", Fake())
    assert out["logins"]["added"] == [
        "claude-code:grind",
        "claude-code:spare",
        "claude-code:clash",
        "claude-code:gone",
        "claude-code:seat",
    ]
    assert set(logins.load(n.node_dir / "home")["logins"]) == set(out["logins"]["added"])
    (n.node_dir / "home" / "logins.yml").write_text("logins: [broken\n")
    told = containers.host_up("contractmatch", Fake())["logins"]
    assert told["added"] == [] and told["passed"][0].startswith("no login added to contractmatch: ")


@pytest.mark.first_shape
def test_before_the_cut_over_a_node_is_given_no_logins(home):
    n = containers.node("contractmatch")
    before = containers.host_up("contractmatch", Fake())
    assert "logins" not in before and not logins.switched(n.node_dir / "home")
    assert (n.node_dir / "home" / "profiles.yml").is_file(), "before the cut-over the profiles are written as today"


@pytest.mark.first_shape
def test_a_switched_home_before_the_cut_over_still_writes_the_nodes_profiles(home):
    """TD-2303: a home with a `logins.yml` is switched, but until the cut-over's marker a node gets its profiles and
    no `logins.yml`, though a team on it lists logins (§4.9e *What decides which shape runs*)."""
    (home / "settings.yml").write_text(CUT_OVER.replace("cut_over: '2026-11-26'\n", ""))
    (home / "logins.yml").write_text(HOME_LOGINS)
    n = containers.node("contractmatch")
    out = containers.host_up("contractmatch", Fake())
    assert "logins" not in out
    assert (n.node_dir / "home" / "profiles.yml").is_file() and not logins.switched(n.node_dir / "home")


def test_an_unreadable_settings_file_after_the_cut_over_adds_no_login_and_says_so(home):
    """TD-2303: where `settings.yml` does not read, the home's last reading says the first shape is off, and the lists
    cannot be read: no login is added, one line says why, and no profile is written."""
    (home / "settings.yml").write_text("teams: [broken\n")
    (home / "logins.yml").write_text(HOME_LOGINS)
    HostStore().save({"first_shape_off": True})
    n = containers.node("contractmatch")
    out = containers.host_up("contractmatch", Fake())
    assert out["logins"] == {"added": [], "passed": ["no login added to contractmatch: settings.yml cannot be read"]}
    assert not (n.node_dir / "home" / "profiles.yml").exists()


def test_an_unreadable_home_logins_file_adds_no_login_and_host_up_goes_on(home):
    """TD-2303: the home's own `logins.yml` broken after the cut-over is a line, never an error that ends `host up`."""
    (home / "settings.yml").write_text(CUT_OVER)
    (home / "logins.yml").write_text("logins: [broken\n")
    out = containers.host_up("contractmatch", Fake())
    assert out["started"] and out["logins"]["added"] == []
    assert [line.startswith("no login added to contractmatch: ") for line in out["logins"]["passed"]] == [True]


def test_host_up_logs_each_login_it_added_and_each_it_passed_over(home):
    """TD-2303: what `provision` did to the node's `logins.yml` is in the runner's log, a line each."""
    (home / "settings.yml").write_text(CUT_OVER)
    (home / "logins.yml").write_text(HOME_LOGINS)
    r = Fake()
    said: list[str] = []
    r.log = said.append
    containers.host_up("contractmatch", r)
    assert "login claude-code:grind added to contractmatch, not signed in" in said
    assert "gemini:absent is no login of kmaster: nothing to copy to contractmatch" in said


def _pinned_node(monkeypatch, tmp_path, *, resolves=True):
    """The node's checkout pins agent-cadence at `ref`, whose tree the home's launcher cache holds (or not)."""
    ref = "c" * 40
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    tree = tmp_path / "cache" / "agent-cadence" / "trees" / ref
    if resolves:
        (tree / "files" / "scripts").mkdir(parents=True)
        (tree / "files" / "scripts" / "check_cadence.py").write_text("x = 1\n")
        (tree / "launcher").mkdir()
        (tree / "launcher" / "INTERFACE").write_text("1\n")
        (tree / "files" / "scripts" / "check.py").symlink_to("check_cadence.py")  # links ship as links (TD-1060)
        (tree / "files" / "gone").symlink_to("nowhere")
        os.chmod(tree / "files" / "scripts" / "check_cadence.py", 0o444)
    from sessionorc import cadence

    monkeypatch.setattr(cadence, "pinned", lambda root: True)
    monkeypatch.setattr(cadence, "pin", lambda root: ("git@example.com:o/agent-cadence.git", ref))
    got = (tree / "files", None) if resolves else (None, "commit cccc is not in the source")
    monkeypatch.setattr(cadence, "tree", lambda root, timeout=0: got)
    return ref


def test_host_up_ships_the_pinned_agent_cadence_tree_into_the_containers_cache(home, tmp_path, monkeypatch):
    """§4.4a, TD-1014 (5): the home copies the tree the node's checkout pins to the node's volume, then
    into the container's launcher cache, where the launcher takes it as made and fetches nothing."""
    ref = _pinned_node(monkeypatch, tmp_path)
    n = containers.node("contractmatch")
    n.node_dir.mkdir(parents=True)
    n.env_file.write_text("XDG_CACHE_HOME=/home/developer/.alt-cache\n")  # the agent's env moves its cache
    r = Fake()
    containers.host_up("contractmatch", r)
    shipped = n.node_dir / "cadence" / ref
    assert (shipped / "files" / "scripts" / "check_cadence.py").read_text() == "x = 1\n"
    assert (shipped / "launcher" / "INTERFACE").is_file()
    assert os.readlink(shipped / "files" / "scripts" / "check.py") == "check_cadence.py"
    assert os.readlink(shipped / "files" / "gone") == "nowhere"
    into = r.execs(containers.CADENCE_INTO_CACHE)
    assert len(into) == 1 and into[0][into[0].index("-u") + 1] == "developer"
    assert into[0][-2:] == [f"/shiftlead/cadence/{ref}", ref]
    # the cache written is the one the agent's launcher reads: the step runs in the agent's env (TD-1057)
    assert into[0][into[0].index("--env-file") + 1] == str(n.env_file)
    said: list[str] = []
    again = Fake()
    again.log = said.append
    containers.host_up("contractmatch", again)  # shipped once: a second run copies nothing new (TD-1058)
    assert sorted(p.name for p in shipped.parent.iterdir()) == [ref]
    assert not [line for line in said if "shipping agent-cadence" in line or "could not be shipped" in line], said
    assert len(again.execs(containers.CADENCE_INTO_CACHE)) == 1
    assert containers.ship_cadence(n, Fake(), "abc123def456", "developer") == ref
    os.chmod(shipped / "files", 0o555)  # as the launcher leaves its trees
    os.chmod(shipped, 0o555)
    containers.host_forget("contractmatch", Fake(ps=""), purge=True)
    assert not n.node_dir.exists()  # the purge removes a read-only tree too


def test_the_cache_script_puts_the_tree_where_the_launcher_reads_it_once(tmp_path):
    """The script run inside, here against a scratch `$HOME`: the tree lands at the launcher's
    `trees/<commit>`, read-only as the launcher leaves its own, and a second run leaves it be."""
    ref = "d" * 40
    src = tmp_path / "shipped" / ref
    (src / "files").mkdir(parents=True)
    (src / "files" / "a.txt").write_text("a\n")
    os.chmod(src / "files" / "a.txt", 0o444)
    os.chmod(src / "files", 0o555)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}
    trees = tmp_path / "home" / ".cache" / "agent-cadence" / "trees"
    stale = trees / f".ship-{ref}"  # an interrupted run's copy, read-only as `cp -a` left it (TD-1059)
    stale.mkdir(parents=True)
    (stale / "stray.txt").write_text("stray\n")
    os.chmod(stale, 0o555)
    for _ in range(2):
        subprocess.run(["sh", "-c", containers.CADENCE_INTO_CACHE, "sh", str(src), ref], env=env, check=True)
    assert [p.name for p in trees.iterdir()] == [ref]
    assert not (trees / ref / "stray.txt").exists() and not (trees / ref / src.name).exists()
    assert (trees / ref / "files" / "a.txt").read_text() == "a\n"
    assert not os.access(trees / ref / "files" / "a.txt", os.W_OK)


def test_a_pin_the_home_cannot_resolve_ships_nothing_and_is_said(home, tmp_path, monkeypatch):
    _pinned_node(monkeypatch, tmp_path, resolves=False)
    said = []
    r = Fake()
    r.log = said.append
    containers.host_up("contractmatch", r)
    assert not r.execs(containers.CADENCE_INTO_CACHE)
    assert not (containers.node("contractmatch").node_dir / "cadence").exists()
    assert any("does not resolve here — commit cccc is not in the source" in s for s in said)


def test_a_copy_that_fails_leaves_nothing_half_shipped(home, tmp_path, monkeypatch):
    _pinned_node(monkeypatch, tmp_path)

    def full(src, dst, symlinks=False):
        Path(dst, "files").mkdir(parents=True)
        os.chmod(Path(dst, "files"), 0o555)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(containers.shutil, "copytree", full)
    said, r = [], Fake()
    r.log = said.append
    containers.host_up("contractmatch", r)
    assert list((containers.node("contractmatch").node_dir / "cadence").iterdir()) == []
    assert not r.execs(containers.CADENCE_INTO_CACHE)
    assert any("could not be shipped to contractmatch — [Errno 28] No space left on device" in s for s in said)


def test_a_cache_step_that_fails_inside_is_said_and_host_up_goes_on(home, tmp_path, monkeypatch):
    _pinned_node(monkeypatch, tmp_path)

    class Refusing(Fake):
        def run(self, cmd, *, check=True, stream=False):
            if containers.CADENCE_INTO_CACHE in cmd:
                self.calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "cp: no space")
            return super().run(cmd, check=check, stream=stream)

    said, r = [], Refusing()
    r.log = said.append
    out = containers.host_up("contractmatch", r)
    assert out["started"] and any("could not be put in contractmatch's cache" in s for s in said)


def test_a_checkout_that_pins_nothing_ships_nothing(home):
    r = Fake()
    containers.host_up("contractmatch", r)
    assert not r.execs(containers.CADENCE_INTO_CACHE)


@pytest.mark.parametrize(
    ("answers", "words"),
    [
        ({"python": "3 11\n"}, "has Python 3.11: the agent needs 3.12+"),
        ({"python": ""}, "has no python3"),
        ({"id": "1234567\n"}, "is uid 1234567 and you are"),
        ({"tmux": ""}, "no tmux in contractmatch after the build"),
        (
            {"up": json.dumps({"outcome": "error", "message": "no such container user"}) + "\n"},
            "up failed .*no such container",
        ),
        (
            {"build": json.dumps({"outcome": "error", "message": "no such Dockerfile"}) + "\n"},
            "build failed .*no such Dockerfile",
        ),
    ],
)
def test_host_up_refuses_naming_what_is_missing(home, answers, words):
    with pytest.raises(ContainerError, match=words):
        containers.host_up("contractmatch", Fake(**answers))


def test_no_wheel_and_no_cli_are_refused_before_anything_runs(home, monkeypatch):
    for w in (paths.home() / "wheels").iterdir():
        w.unlink()
    r = Fake()
    with pytest.raises(ContainerError, match="no wheel under .*promote first"):
        containers.host_up("contractmatch", r)
    assert not r.execs("shiftlead-agent serve")
    plain = Runner(log=lambda line: None)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    with pytest.raises(ContainerError, match="devcontainer CLI is not on the home"):
        containers.host_up("contractmatch", plain)
    assert plain.calls == []


def test_status_and_reach_are_derived_from_the_entry(home):
    r = Fake(pid="7\n")
    containers.write_node(containers.node("contractmatch"), "developer")
    out = containers.host_status("contractmatch", r)
    assert out["container"] == "abc123def456" and out["state"] == "running" and out["pid"] == 7
    assert out["reach"]["terminal"] == "docker exec -u developer -it abc123def456 tmux attach"
    assert out["reach"]["container"] == "abc123def456" and out["reach"]["user"] == "developer"
    assert out["reach"]["name"] == "shiftlead-node-cm"
    # VS Code attaches to *this* container by docker's name — the `dev-container+` form would open
    # the person's own container from the repo's definition (3c.5)
    link = out["reach"]["vscode"].removeprefix("vscode://vscode-remote/attached-container+")
    head, _, path = link.removesuffix("?windowId=_blank").partition("/")
    assert (
        json.loads(bytes.fromhex(head)) == {"containerName": "/shiftlead-node-cm"} and "/" + path == out["devcontainer"]
    )
    gone = containers.host_status("contractmatch", Fake(ps=""))
    assert gone["container"] is None and gone["state"] is None and "reach" not in gone
    # what the home records on the link when the node dials in, and what the terminal runs
    n = containers.node("contractmatch")
    assert containers.observe_reach(n, Fake(inspect="exited\n")) is None
    assert containers.observe_reach(n, Fake(ps="")) is None
    assert containers.observe_reach(n, Fake())["container"] == "abc123def456"
    argv = containers.attach_argv_in(
        containers.terminal_road({"container": "abc123def456", "user": "developer"}), "ao-cm-w"
    )
    assert argv[:6] == ["docker", "exec", "-u", "developer", "-it", "abc123def456"]
    assert argv[6:] == ["tmux", "attach", "-t", "=ao-cm-w:"]  # no mouse option: the browser's (TD-174)


# -- forget ------------------------------------------------------------------------------------------------


def test_forget_removes_the_container_the_link_directory_and_the_entry_and_keeps_the_volume(home):
    n = containers.node("contractmatch")
    n.link_dir.mkdir(parents=True)
    (n.node_dir / "home" / "runs").mkdir(parents=True)
    r = Fake()
    out = containers.host_forget("contractmatch", r)
    assert ["docker", "rm", "-f", "abc123def456"] in r.calls
    assert not n.link_dir.exists() and (n.node_dir / "home" / "runs").is_dir()
    assert out["entry_removed"] is True and out["volume_kept"] is True
    text = (home / "hosts.yml").read_text()
    assert "contractmatch" not in text and "laptop: {volatile: true}   # a machine" in text  # the comment survived
    with pytest.raises(ContainerError, match="not a container node"):
        containers.node("contractmatch")


def test_forget_purge_deletes_the_volume_and_a_list_shaped_nodes_entry_is_understood(home, tmp_path):
    n = containers.node("contractmatch")
    (n.node_dir / "home").mkdir(parents=True)
    containers.host_forget("contractmatch", Fake(ps=""), purge=True)
    assert not n.node_dir.exists()
    f = tmp_path / "h.yml"
    f.write_text("local: {name: k}\nnodes:\n  - a\n  - b   # gone\n  - c\n")
    assert containers.remove_node_entry(f, "b") is True
    assert f.read_text() == "local: {name: k}\nnodes:\n  - a\n  - c\n"
    assert containers.remove_node_entry(f, "zzz") is False


def test_the_last_entry_leaves_an_empty_nodes_key(tmp_path):
    f = tmp_path / "h.yml"
    f.write_text("local:\n  name: k\nnodes:\n  contractmatch:\n    container: {devcontainer: ~/contractmatch}\n")
    assert (
        containers.remove_node_entry(f, "contractmatch") is True
    )  # seen live 2026-09-17: `nodes:` alone parses as None
    assert f.read_text() == "local:\n  name: k\nnodes:\n"
    f.write_text("nodes:\n  - only\n")
    assert containers.remove_node_entry(f, "only") is True and f.read_text() == "nodes:\n"


def test_a_shape_it_cannot_edit_cleanly_is_refused_not_rewritten(tmp_path):
    f = tmp_path / "h.yml"
    text = 'nodes: {"contractmatch": {container: {devcontainer: /x}}, laptop: {}}\n'
    f.write_text(text)
    with pytest.raises(ContainerError, match="remove it by hand"):
        containers.remove_node_entry(f, "contractmatch")
    assert f.read_text() == text


async def test_the_home_closes_a_forgotten_hosts_records_and_keeps_them(agent):
    from test_link import record

    agent.sessions.clear()
    agent._take_records("laptop", [record("ao-x-w"), record("ao-x-v", state="exited")], whole=True)
    async with LocalClient() as c:
        out = await c.call("forget_host", host="laptop")
        assert out == {"host": "laptop", "closed": 2, "kept": 2}
        listed = {s["id"]: s for s in await c.call("list")}
        assert listed["ao-x-w@laptop"]["state"] in ("closed", "unreachable")  # closed under the overlay
        assert agent.remote["laptop"]["ao-x-w"].state == "closed"
        with pytest.raises(Exception, match="cannot forget itself"):
            await c.call("forget_host", host=agent.host)
    async with LocalClient(caller="ao-x-w") as c:  # a session: refused
        with pytest.raises(Exception, match="a person's own act"):
            await c.call("forget_host", host="laptop")


# -- the promote's wheel -----------------------------------------------------------------------------------


def test_the_promote_writes_the_wheel_of_what_it_installed_and_keeps_the_newest(home, monkeypatch):
    wheels = paths.home() / "wheels"
    calls = []

    def fake_pip(cmd):
        calls.append(cmd)
        Path(cmd[cmd.index("-w") + 1], "shiftlead-9.9.9-py3-none-any.whl").write_bytes(b"new")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    for i in range(3):
        p = wheels / f"shiftlead-0.0.{i}-py3-none-any.whl"
        p.write_bytes(b"old")
        os.utime(p, (1_000_000 + i, 1_000_000 + i))
    built = containers.write_wheel(fake_pip, keep=2)
    assert built is not None and built.name == "shiftlead-9.9.9-py3-none-any.whl"
    assert calls[0][:5] == [calls[0][0], "-m", "pip", "wheel", "--no-deps"] and calls[0][-1].startswith("/")
    assert sorted(p.name for p in wheels.iterdir()) == [
        "shiftlead-0.0.2-py3-none-any.whl",
        "shiftlead-9.9.9-py3-none-any.whl",
    ]
    assert containers.newest_wheel().name == "shiftlead-9.9.9-py3-none-any.whl"
    failing = lambda cmd: subprocess.CompletedProcess(cmd, 1, "", "no network")  # noqa: E731
    assert containers.write_wheel(failing) is None  # never fatal to the promote: None and a line
    assert containers.newest_wheel().name == "shiftlead-9.9.9-py3-none-any.whl"  # the last one stands


# -- the supervisor (design §4.4a "The home supervises it", step 3c.3) ---------------------------------


@pytest.mark.parametrize(
    ("cstate", "alive", "why", "expected"),
    [
        (None, False, "", ("up", "container gone — bringing it up")),
        ("gone", False, "", ("up", "container gone — bringing it up")),
        ("exited", False, "closed by the other end", ("up", "container exited — bringing it up")),
        ("paused", False, "", ("unpause", "container paused — unpausing it")),
        ("dead", False, "", ("up", "container dead — bringing it up")),
        ("running", False, "", ("start", "agent not running inside — starting it")),
        (
            "running",
            True,
            "refused: link protocol 0 here is 1: promote both ends to one build",
            ("provision", "agent inside is an older build — re-provisioning it"),
        ),
        ("running", True, "refused: cm is not an authorised node", ("wait", containers.WAITING)),  # not ours to fix
        ("running", True, "closed by the other end", ("wait", containers.WAITING)),  # alive and dialing: wait
        ("running", True, "", ("wait", containers.WAITING)),
    ],
)
def test_the_decision_over_what_the_tick_observed(cstate, alive, why, expected):
    assert containers.decide(cstate, alive, why) == expected


@pytest.mark.parametrize(
    ("cstate", "alive", "expected"),
    [
        (None, False, ("wait", "container gone — volatile, left as the person left it")),
        ("exited", False, ("wait", "container exited — volatile, left as the person left it")),
        ("paused", False, ("wait", "container paused — volatile, left as the person left it")),
        ("running", False, ("start", "agent not running inside — starting it")),  # inside a running one: still ours
        ("running", True, ("wait", containers.WAITING)),
    ],
)
def test_a_volatile_node_is_never_started_by_the_home(cstate, alive, expected):
    """Design §4.4a: `volatile: true` is right for a container the person stops — the home starts
    the agent inside a running one, and never the container itself (3c.4)."""
    assert containers.decide(cstate, alive, "", volatile=True) == expected


def test_observe_and_act_through_the_seam(home):
    n = containers.node("contractmatch")
    assert containers.observe(n, Fake(ps="")) == (None, False, "")
    assert containers.observe(n, Fake(inspect="exited\n")) == ("exited", False, "")
    containers.write_node(n, "developer")
    assert containers.observe(n, Fake(pid="")) == ("running", False, "developer")
    assert containers.observe(n, Fake(pid="9\n")) == ("running", True, "developer")
    r = Fake(pid="")
    containers.act(n, r, "start", "developer")
    assert len(r.execs("shiftlead-agent serve")) == 1 and not [c for c in r.calls if c[0] == r.cli]
    r = Fake(pid="9\n")
    containers.act(n, r, "provision", "developer")
    assert r.execs("pip install") and r.execs("kill $p") and r.execs("shiftlead-agent serve")
    r = Fake(ps="")
    with pytest.raises(ContainerError, match="went away"):
        containers.act(n, r, "start", "developer")
    r = Fake(inspect="paused\n")
    containers.act(n, r, "unpause", "")
    assert ["docker", "unpause", "abc123def456"] in r.calls
    r = Fake()
    containers.act(n, r, "up", "")
    assert [c[1] for c in r.calls if c[0] == r.cli] == ["up"]  # the whole idempotent host_up, the container kept


@pytest.fixture
def container_home(tmp_path, monkeypatch):
    """A home whose hosts.yml names a container node `cm`; set up before the `agent` fixture reads
    the same SHIFTLEAD_HOME."""
    h = tmp_path / "home"
    h.mkdir()
    checkout = tmp_path / "cm"
    (checkout / ".devcontainer").mkdir(parents=True)
    (checkout / ".devcontainer" / "devcontainer.json").write_text('{"image": "python:3.12", "remoteUser": "developer"}')
    (h / "hosts.yml").write_text(
        f"local:\n  name: kmaster\nnodes:\n  cm:\n    person: true\n    container: {{devcontainer: {checkout}}}\n"
    )
    (h / "wheels").mkdir()
    (h / "wheels" / "shiftlead-0.0.1-py3-none-any.whl").write_bytes(b"wheel")
    monkeypatch.setattr(containers, "SUPERVISE_FIRST", 0.05)
    monkeypatch.setattr(containers, "SUPERVISE_MAX", 0.2)
    monkeypatch.setattr(containers, "SUPERVISE_GRACE", 0.15)
    # The agent's default runner is `containers.Runner(...)`, looked up per round — so the fake is
    # in place before the agent's first tick, which runs the moment the `agent` fixture starts it.
    holder = {"make": lambda: Fake(ps=""), "fakes": []}

    def make(**kw):
        f = holder["make"]()
        holder["fakes"].append(f)
        return f

    monkeypatch.setattr(containers, "Runner", make)
    return holder


async def test_the_home_brings_a_gone_container_back_and_says_so_on_the_card(container_home, agent):
    from conftest import wait_for
    from test_link import record

    fakes = container_home["fakes"]  # the default fake: the container is gone
    agent._take_records("cm", [record("ao-cm-w", host="cm")], whole=True)
    assert await wait_for(lambda: bool(fakes), timeout=5.0, step=0.05)
    assert await wait_for(lambda: "done, waiting" in agent.supervision["cm"]["doing"], timeout=5.0, step=0.05)
    sup = agent.supervision["cm"]
    assert sup["doing"] == "container gone — bringing it up: done, waiting for it to dial in" and sup["attempts"] == 0
    assert [c for c in fakes[0].calls if c[0] == fakes[0].cli][1][1] == "up"  # the whole idempotent host_up
    assert fakes[0].execs("shiftlead-agent serve")
    v = agent._view(agent.remote["cm"]["ao-cm-w"])
    assert v["state"] == "unreachable" and v["host_link"]["supervisor"]["doing"] == sup["doing"]
    # the link comes up: the supervisor stands down and the overlay is plain again
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked"}
    assert await wait_for(lambda: "cm" not in agent.supervision, timeout=5.0, step=0.05)
    assert "supervisor" not in agent._view(agent.remote["cm"]["ao-cm-w"])["host_link"]


@pytest.fixture
def volatile_home(container_home, tmp_path):
    """`container_home` with `volatile: true` on the node and a stopped container — before the
    `agent` fixture's first tick, which would otherwise bring it up."""
    hosts_yml = tmp_path / "home" / "hosts.yml"
    hosts_yml.write_text(hosts_yml.read_text().replace("    container:", "    volatile: true\n    container:"))
    container_home["make"] = lambda: Fake(inspect="exited\n")
    return container_home


async def test_the_home_derives_a_container_nodes_reach_when_it_dials_in(container_home, agent):
    """3c.5: one docker look per hello, kept on the link state, so every card of the node carries
    `host_link.reach` — and a look that fails, or a node not running, leaves no reach."""
    from conftest import wait_for
    from test_link import record

    # The user comes from the node's own definition, which the supervisor's provision writes: a node
    # that dials in has one. Read before that write lands (a slow CI runner) the user was `root` (TD-285).
    # The provision runs only while the link is down, so the link comes up once it has: up first, and a
    # loaded run whose first tick came late never provisioned at all (TD-1050, TD-1068). It provisions
    # only a container it finds gone (the fixture's fake), so the running one with its agent alive
    # takes over after: swapped first, a round whose runner was made late found it alive and waited,
    # writing nothing (TD-1050).
    node = containers.container_nodes()["cm"]
    assert await wait_for(node.config.is_file, timeout=10.0, step=0.05)
    container_home["make"] = lambda: Fake(pid="9\n")
    agent._take_records("cm", [record("ao-cm-w", host="cm")], whole=True)
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked"}
    assert await wait_for(lambda: "cm" not in agent.supervision, timeout=5.0, step=0.05)
    await agent._note_reach("cm")
    reach = agent.links["cm"]["reach"]
    assert reach["container"] == "abc123def456" and reach["user"] == "developer"
    assert reach["vscode"].startswith("vscode://vscode-remote/attached-container+")
    assert agent._view(agent.remote["cm"]["ao-cm-w"])["host_link"]["reach"] == reach
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked"}  # a new link: derived again, or not
    container_home["make"] = lambda: Fake(ps="")
    await agent._note_reach("cm")
    assert "reach" not in agent.links["cm"]
    agent.links["cm"] = {"up": False, "since": "now", "why": "down"}
    await agent._note_reach("cm")
    assert "reach" not in agent.links["cm"]
    await agent._note_reach("laptop")  # not a container node: nothing


async def test_a_stopped_volatile_container_is_left_alone_and_the_card_says_so(volatile_home, agent):
    from conftest import wait_for
    from test_link import record

    assert containers.container_nodes()["cm"].volatile is True
    fakes = volatile_home["fakes"]
    agent._take_records("cm", [record("ao-cm-w", host="cm")], whole=True)
    assert await wait_for(
        lambda: "volatile" in agent.supervision.get("cm", {}).get("doing", ""), timeout=5.0, step=0.05
    )
    await asyncio.sleep(0.4)  # a few rounds of the grace
    assert agent.supervision["cm"]["doing"] == "container exited — volatile, left as the person left it"
    assert not [c for f in fakes for c in f.calls if c[0] == f.cli]  # no `up`, ever
    assert agent._view(agent.remote["cm"]["ao-cm-w"])["host_link"]["supervisor"]["doing"].startswith("container exited")


async def test_a_failing_action_backs_off_and_the_card_says_why(container_home, agent):
    from conftest import wait_for

    fakes = container_home["fakes"]
    container_home["make"] = lambda: Fake(
        pid="", up=json.dumps({"outcome": "error", "message": "no space left"}) + "\n", ps=""
    )
    assert await wait_for(lambda: agent.supervision.get("cm", {}).get("attempts", 0) >= 2, timeout=5.0, step=0.05)
    sup = agent.supervision["cm"]
    assert "failed — devcontainer up failed for cm: no space left" in sup["doing"] and sup["error"]
    assert len(fakes) >= 2  # retried, with backoff, not on every tick
    # running, the agent alive, the link not up yet: nothing to do but wait
    container_home["make"] = lambda: Fake(pid="9\n")
    agent.supervision["cm"]["next"] = 0.0
    assert await wait_for(
        lambda: (
            "waiting for it to dial in" in agent.supervision["cm"]["doing"] and not agent.supervision["cm"]["error"]
        ),
        timeout=5.0,
        step=0.05,
    )


def test_backoff_starts_at_first_and_doubles_to_max_and_a_success_resets(container_home, agent, monkeypatch):
    monkeypatch.setattr(containers, "SUPERVISE_FIRST", 5.0)
    monkeypatch.setattr(containers, "SUPERVISE_MAX", 30.0)
    monkeypatch.setattr(containers, "SUPERVISE_GRACE", 1.0)
    sup = {"doing": "", "since": "", "attempts": 0, "next": 0.0, "error": ""}
    delays = []
    for _ in range(5):
        agent._supervised("cm", sup, "x: failed", failed=True)
        delays.append(round(sup["next"] - __import__("time").monotonic(), 1))
    assert delays == [5.0, 10.0, 20.0, 30.0, 30.0] and sup["attempts"] == 5 and sup["error"]
    agent._supervised("cm", sup, "x: done", failed=False)
    assert sup["attempts"] == 0 and not sup["error"] and round(sup["next"] - __import__("time").monotonic(), 1) == 1.0


async def test_a_runner_can_be_cancelled_mid_action_and_shutdown_and_forget_do_it(container_home, agent):
    import threading
    import time as _time

    from conftest import wait_for

    started = threading.Event()

    class Slow(Fake):
        def run(self, cmd, *, check=True, stream=False):
            if cmd[0] == self.cli and cmd[1] == "build":
                started.set()
                while not self.cancelled:  # a build that takes as long as it is allowed to
                    _time.sleep(0.01)
                raise ContainerError("cancelled")
            return super().run(cmd, check=check, stream=stream)

    container_home["make"] = lambda: Slow(ps="")
    assert await wait_for(started.is_set, timeout=5.0, step=0.05)  # awaited: the tick runs on this loop
    task, r = agent._supervising["cm"]
    async with LocalClient() as c:
        await c.call("forget_host", host="cm")  # a person forgot it: the action in flight is cut
    assert r.cancelled and "cm" not in agent.supervision
    assert await wait_for(task.done, timeout=5.0, step=0.05)
    # a real Runner's process is terminated by cancel
    real = Runner(log=lambda line: None)
    holder = {}

    def go():
        try:
            real.run(["sleep", "30"])
        except ContainerError as e:
            holder["err"] = str(e)

    t = threading.Thread(target=go)
    t.start()
    assert wait_for_sync(lambda: real.proc is not None, timeout=5.0)
    real.cancel()
    t.join(5.0)
    assert not t.is_alive() and holder["err"] == "cancelled"


# -- a promote leaves a node behind: the build, said in the hello (found live 2026-09-18) -----------------


def test_the_nodes_identity_mode_is_said_at_the_home_and_a_change_restarts_the_agent(home, monkeypatch):
    """The node's `hosts.yml` is rewritten from the home on every provision, so a mode set by hand
    inside lasts until the next promote. `nodes.<name>.identity` is where it is said (§4.8a), and
    the agent reads it once at start — so a changed entry restarts an agent that is otherwise current."""
    monkeypatch.setattr(identity, "DEFAULT_MODE", "observe")  # conftest patches it to `off` for the suite
    n = containers.node("contractmatch")
    ours = containers.home_build()
    (n.node_dir / "home").mkdir(parents=True)
    (n.node_dir / "home" / "agent.build").write_text(ours + "\n")
    out = containers.host_up("contractmatch", Fake(pid="4242\n"))
    node_hosts = n.node_dir / "home" / "hosts.yml"
    assert out["restarted"] is False and "identity" not in node_hosts.read_text()  # unsaid: the node's default
    hosts_yml = paths.home() / "hosts.yml"
    said = hosts_yml.read_text()

    hosts_yml.write_text(said.replace("    container:", "    identity: enforce\n    container:"))
    r = Fake(pid="4242\n")
    out = containers.host_up("contractmatch", r)
    assert yaml.safe_load(node_hosts.read_text())["local"]["identity"] == "enforce"
    assert out["restarted"] is True and r.execs("kill $p") and len(r.execs("shiftlead-agent serve")) == 1
    r = Fake(pid="4242\n")
    assert containers.host_up("contractmatch", r)["restarted"] is False and not r.execs("kill $p")  # said once

    # a word that is no mode is left out, so the node reads its default — never silently `off`
    hosts_yml.write_text(said.replace("    container:", "    identity: enforced\n    container:"))
    containers.host_up("contractmatch", Fake(pid="4242\n"))
    assert "identity" not in node_hosts.read_text()

    # an unquoted `off`, which YAML reads as False, is the word, and the node reads it as `off` too (TD-3186)
    hosts_yml.write_text(said.replace("    container:", "    identity: off\n    container:"))
    assert identity.mode_of(containers.node("contractmatch").identity) == "off"
    containers.host_up("contractmatch", Fake(pid="4242\n"))
    assert yaml.safe_load(node_hosts.read_text())["local"]["identity"] == "off"
    for unsaid in ("", "    identity:\n", "    identity: on\n", "    identity: nonsense\n"):
        hosts_yml.write_text(said.replace("    container:", f"{unsaid}    container:"))
        assert identity.mode_of(containers.node("contractmatch").identity) == "observe", unsaid


def test_a_build_is_the_wheels_content_and_an_agent_on_an_older_one_is_restarted(home):
    """Every promote writes `shiftlead-0.0.1-…whl` again, so a build is named by content. `host_up`
    on a node whose agent is alive used to install the new wheel and leave the old process
    running the code it had loaded; the agent is now started with its build in its environment
    and beside its pidfile, and one that is behind is restarted."""
    n = containers.node("contractmatch")
    wheel = paths.home() / "wheels" / "shiftlead-0.0.1-py3-none-any.whl"
    ours = containers.home_build()
    assert ours == containers.build_id(wheel) and len(ours) == 12
    (n.node_dir / "wheels").mkdir(parents=True)
    (n.node_dir / "wheels" / wheel.name).write_bytes(b"older")  # the same size as b"wheel": copied by content
    r = Fake(pid="4242\n")  # alive, and started before builds were recorded
    out = containers.host_up("contractmatch", r)
    assert out["restarted"] is True and containers.node_build(n) == ours
    assert r.execs("kill $p") and len(r.execs("shiftlead-agent serve")) == 1
    stop = r.execs("kill $p")[0][-1]  # waits for the old agent to go, then takes it down hard: never two
    assert "kill -0 $p" in stop and "kill -9 $p" in stop
    assert r.calls.index(r.execs("kill $p")[0]) < r.calls.index(r.execs("shiftlead-agent serve")[0])
    start = r.execs("shiftlead-agent serve")[0]
    assert f"SHIFTLEAD_BUILD={ours}" in start and f"echo {ours} > /shiftlead/home/agent.build" in start[-1]
    # and the supervisor's decision: linked and behind is `provision`, as a protocol refusal is
    assert containers.decide("running", True, "linked", stale=True)[0] == "provision"
    assert containers.decide("running", True, "linked", stale=False) == ("wait", containers.WAITING)
    assert containers.decide("exited", False, "", stale=True, volatile=True)[0] == "wait"  # never starts a volatile one


async def test_a_linked_node_behind_the_homes_build_is_reprovisioned_and_one_level_is_left_alone(
    container_home, agent, monkeypatch
):
    from conftest import wait_for

    fakes = container_home["fakes"]
    container_home["make"] = lambda: Fake(pid="9\n")
    ours = containers.home_build()
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked"}
    agent._note_build("cm", ours)
    assert "stale" not in agent.links["cm"] and agent.links["cm"]["build"] == ours
    # whatever the first tick started before the link was "up" has finished and its record is gone —
    # a loaded run can still hold it, with the fixture's short grace, when the build goes stale below
    # (TD-1169); from here on, nothing
    assert await wait_for(
        lambda: "cm" not in agent._supervising and "cm" not in agent.supervision, timeout=5.0, step=0.05
    )
    before = len(fakes)
    await asyncio.sleep(0.3)
    assert not [f for f in fakes[before:] if f.execs("pip install")]  # level with the home: nothing to do
    # a grace far wider than the quiet window read below, ended by hand: a loaded run's late tick
    # can never outlast it (TD-1169)
    monkeypatch.setattr(containers, "SUPERVISE_GRACE", 30.0)
    agent._note_build("cm", "")  # an agent started before builds existed, or on an older wheel
    assert "the node runs build unknown" in agent.links["cm"]["stale"]
    # behind, and linked: nothing for one grace — a promote restarts this agent a second after it
    # writes the wheel, and the process being stopped must not start an install it cannot finish
    assert await wait_for(lambda: "cm" in agent.supervision, timeout=5.0, step=0.05)  # noticed on a tick…
    assert agent.supervision["cm"]["next"] > time.monotonic() + 20  # …its first look a grace away…
    await asyncio.sleep(0.5)
    assert not [f for f in fakes[before:] if f.execs("pip install")]  # …and left alone for the grace
    agent.supervision["cm"]["next"] = 0.0  # the grace ends
    assert await wait_for(
        lambda: any(f.execs("pip install") and f.execs("kill $p") for f in fakes[before:]), timeout=5.0, step=0.05
    )
    assert "older build — re-provisioning it" in agent.supervision["cm"]["doing"]
    # a link that outlives a new wheel at the home: asked again on the tick, with no new hello
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked", "build": ours}
    assert await wait_for(lambda: "cm" not in agent.supervision, timeout=5.0, step=0.05)  # level: stood down
    wheel = paths.home() / "wheels" / "shiftlead-0.0.1-py3-none-any.whl"
    wheel.write_bytes(b"a newer promote")
    assert await wait_for(lambda: "stale" in agent.links["cm"], timeout=5.0, step=0.05)
    assert containers.home_build() in agent.links["cm"]["stale"] and containers.home_build() != ours
    agent.links["laptop"] = {"up": True, "since": "now", "why": "linked"}
    agent._note_build("laptop", "abc")  # a machine node: recorded, never `stale` — the home does not install there
    assert agent.links["laptop"] == {"up": True, "since": "now", "why": "linked", "build": "abc"}


async def test_a_link_that_drops_during_the_stale_grace_is_looked_at_at_once(container_home, agent, monkeypatch):
    """Review of PR #228: the grace is for a node that is linked and merely behind. If its link
    drops while the grace runs, the container may really be gone, and a down link is never made
    to wait."""
    from conftest import wait_for

    fakes = container_home["fakes"]
    container_home["make"] = lambda: Fake(pid="9\n")
    agent.links["cm"] = {"up": True, "since": "now", "why": "linked"}
    agent._note_build("cm", containers.home_build())
    assert await wait_for(lambda: "cm" not in agent._supervising and "cm" not in agent.supervision, timeout=5.0)
    before = len(fakes)
    monkeypatch.setattr(containers, "SUPERVISE_GRACE", 30.0)
    agent._note_build("cm", "")  # behind: a record with a 30 s grace
    assert await wait_for(lambda: "cm" in agent.supervision, timeout=5.0, step=0.05)
    container_home["make"] = lambda: Fake(ps="")  # and now the container is gone
    agent.links["cm"] = {"up": False, "since": "now", "why": "closed by the other end"}
    assert await wait_for(
        lambda: any(c[0] == f.cli and c[1] == "up" for f in fakes[before:] for c in f.calls), timeout=5.0, step=0.05
    )  # brought up within ticks, not after the 30 s
