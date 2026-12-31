"""A container node (design §4.4a "A container node", TD-057 step 3c.2): the home brings a
devcontainer up from a repo's own definition, installs the agent in it at its own version, and
starts it — `ao host up|rebuild|forget|status`.

The person's part is one `nodes:` entry in the home's `hosts.yml`:

```yaml
nodes:
  contractmatch:
    container: {devcontainer: ~/contractmatch}   # the checkout whose .devcontainer defines the image
    person: false                                # required: no person at this node (design §4.4a)
    identity: enforce                            # optional: the node's identity mode (design §4.8a)
```

Everything else is derived, under `~/.shiftlead/nodes/<name>/.devcontainer/`. Two generated
definitions from the repo's: **`base.json`** is the repo's image — `image` or `build` with its
paths re-anchored, and the repo's `features` — with the person's `mounts`, `customizations` and
`containerEnv` dropped (they carry the person's credentials), built once by `devcontainer build`
and tagged `shiftlead-node-<name>-base`; **`devcontainer.json`** is the node's container, built from
a one-stage **generated Dockerfile** on that base that installs tmux as root, with the repo's
`remoteUser`, lifecycle commands and ports kept, each dropped mount stood in by an empty tmpfs at
the same target, the checkout mounted at the **same absolute path** inside as outside, and
shiftlead's two mounts added. (A local devcontainer *feature* was the first shape; the CLI takes
one only from the workspace's own `.devcontainer/`, which is the repo's — seen live 2026-09-17 —
so the tmux layer is a stage of shiftlead's own on the repo's image instead.) `~/.shiftlead/nodes/<name>/` is
`/shiftlead` inside: `/shiftlead/home` the node's `SHIFTLEAD_HOME`, `/shiftlead/venv` the agent at the
home's version from the wheel the promote wrote (`~/.shiftlead/wheels/`), `/shiftlead/link` the
home's per-node link socket directory (step 3c.1).

Every external call goes through one seam, `Runner.run`, so the suite drives `up` and the
provisioning with a fake `devcontainer`/`docker` recording the calls; the live check on kmaster
is not in the suite (docker is not in `pdm run test`).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from sessionorc import adapters, builtinstore, cadence, hosts, identity, logins, paths, teamstore, yamltext
from sessionorc import settings as settings_mod
from sessionorc.models import is_ended
from sessionorc.tmux import attach_argv as tmux_attach_argv

INSIDE = "/shiftlead"  # the node's volume, inside
INSIDE_HOME = f"{INSIDE}/home"
INSIDE_VENV = f"{INSIDE}/venv"
PATH_AO = "/usr/local/bin/ao"  # the link to the venv's `ao` the node's Dockerfile makes
PATH_AGENT_CADENCE = "/usr/local/bin/agent-cadence"  # and to its `agent-cadence`, the vendored launcher (TD-1014)
log = logging.getLogger("sessionorc.containers")
INSIDE_LINK = f"{INSIDE}/link"
INSIDE_WHEELS = f"{INSIDE}/wheels"
INSIDE_PROFILES = f"{INSIDE}/profiles"
INSIDE_ENV = f"{INSIDE}/env"
INSIDE_CADENCE = f"{INSIDE}/cadence"  # the pinned agent-cadence trees the home ships (§4.4a, TD-1014)
ID_LABEL = "dev.shiftlead.node"  # the id label `devcontainer up` keys the container on: ours, never VS Code's
PIDFILE = f"{INSIDE_HOME}/agent.pid"
AGENT_LOG = f"{INSIDE_HOME}/agent.log"
MIN_PYTHON = (3, 12)
# The keys of the repo's definition that are the person's, not the image's: dropped, each mount
# replaced by an empty tmpfs at its target (a lifecycle script may assume the path).
DROPPED = ("mounts", "customizations", "containerEnv")

BASE_IMAGE = "shiftlead-node-{name}-base"  # what `devcontainer build` tags the repo's image as
INSTALL_TMUX = """#!/bin/sh
# shiftlead's layer on the repo's image: tmux with whatever package manager the image has. The
# agent is not installed here — the home installs its own wheel onto the node's volume.
set -e
if command -v tmux >/dev/null 2>&1; then exit 0; fi
if command -v apt-get >/dev/null 2>&1; then
  apt-get update && apt-get install -y --no-install-recommends tmux && rm -rf /var/lib/apt/lists/*
elif command -v apk >/dev/null 2>&1; then
  apk add --no-cache tmux
elif command -v dnf >/dev/null 2>&1; then
  dnf install -y tmux && dnf clean all
elif command -v microdnf >/dev/null 2>&1; then
  microdnf install -y tmux && microdnf clean all
else
  echo "shiftlead: no package manager found to install tmux (tried apt-get, apk, dnf, microdnf)" >&2
  exit 1
fi
"""


class ContainerError(Exception):
    """`ao host` refuses, naming what is missing or wrong."""


@dataclass
class ContainerNode:
    """One `nodes:` entry with a `container:` block, and where its things live on the home."""

    name: str
    devcontainer: Path  # the checkout whose `.devcontainer/devcontainer.json` defines the image
    volatile: bool = False  # `volatile: true`: one the person stops — a stopped container is left alone (3c.4)
    # `identity: off|observe|enforce` (§4.8a): the node's mode, said at the home because the node's
    # `hosts.yml` is rewritten from here on every provision. '' or a word that is no mode = the default.
    identity: str = ""
    # `person: false|true` (§4.4a *A node that carries no person*): None where the entry says neither, which
    # `ao host up` refuses; false is written into the node's own `hosts.yml` as `local: {person: false}`
    person: bool | None = None

    @property
    def repo_config(self) -> Path:
        return self.devcontainer / ".devcontainer" / "devcontainer.json"

    @property
    def node_dir(self) -> Path:
        return paths.home() / "nodes" / self.name

    @property
    def config_dir(self) -> Path:
        # Literally `.devcontainer`: the devcontainer CLI takes a local feature only from a child of
        # a folder of that name (seen live, 2026-09-17: "Resolved path must be a child of the
        # .devcontainer/ folder").
        return self.node_dir / ".devcontainer"

    @property
    def config(self) -> Path:
        return self.config_dir / "devcontainer.json"

    @property
    def base_config(self) -> Path:
        return self.config_dir / "base.json"

    @property
    def base_image(self) -> str:
        return BASE_IMAGE.format(name=self.name)

    @property
    def link_dir(self) -> Path:
        return paths.links_dir() / self.name

    @property
    def env_file(self) -> Path:
        return self.node_dir / "env"


def container_nodes() -> dict[str, ContainerNode]:
    """The `nodes:` entries that are containers on this machine: `{container: {devcontainer: …}}`.
    An entry of another shape is a machine, not ours."""
    out: dict[str, ContainerNode] = {}
    for name, flags in hosts.nodes().items():
        c = flags.get("container")
        if isinstance(c, dict) and isinstance(c.get("devcontainer"), str) and c["devcontainer"].strip():
            out[name] = ContainerNode(
                name,
                Path(c["devcontainer"].strip()).expanduser().resolve(),
                volatile=hosts._flag(flags.get("volatile")),
                identity=hosts._identity(flags.get("identity")),
                person=None if flags.get("person") is None else hosts.person_flag(flags["person"], f"nodes: {name}"),
            )
    return out


def node(name: str) -> ContainerNode:
    n = container_nodes().get(name)
    if n is None:
        raise ContainerError(
            f"{name} is not a container node: add `nodes: {{{name}: {{container: {{devcontainer: <checkout>}}}}}}` "
            f"to {hosts.hosts_file()}"
        )
    return n


# -- the generated definition ----------------------------------------------------------------------


def _strip_jsonc(text: str) -> str:
    """devcontainer.json is JSON with comments and trailing commas; take both out, and only
    outside strings — a `//` in a URL, a `/*` or a `,}` in a command are content."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':  # copy a string whole, escapes included
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in "}]":
            k = len(out) - 1  # a trailing comma: the last non-blank thing before this bracket
            while k >= 0 and out[k].isspace():
                k -= 1
            if k >= 0 and out[k] == ",":
                del out[k]
            out.append(c)
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def read_definition(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(_strip_jsonc(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise ContainerError(f"no devcontainer definition at {path}") from None
    except ValueError as e:
        raise ContainerError(f"{path} does not parse as devcontainer.json: {e}") from None
    if not isinstance(doc, dict):
        raise ContainerError(f"{path} is not a JSON object")
    return doc


def _mount_target(m: Any) -> str | None:
    if isinstance(m, dict):
        t = m.get("target")
        return t if isinstance(t, str) and t else None
    if isinstance(m, str):
        for part in m.split(","):
            k, _, v = part.partition("=")
            if k.strip() in ("target", "dst", "destination") and v.strip():
                return v.strip()
    return None


def _reanchor(build: Any, base: Path) -> Any:
    """`build.dockerfile` and `build.context` are relative to the repo's `.devcontainer/`; the
    generated file lives elsewhere, so they become absolute."""
    if not isinstance(build, dict):
        return build
    out = dict(build)
    for key in ("dockerfile", "context"):
        v = out.get(key)
        if isinstance(v, str) and v and not os.path.isabs(v):
            out[key] = str((base / v).resolve())
    return out


IMAGE_KEYS = ("image", "build", "dockerFile", "context", "features", "hostRequirements")


def generate_base(repo: dict[str, Any], *, name: str, repo_config_dir: Path) -> dict[str, Any]:
    """The repo's image and nothing of the person's (design §4.4a "The home generates the
    container's definition from the repo's, and keeps the repo's mounts out of it"): what
    `devcontainer build` builds and tags as the base."""
    out: dict[str, Any] = {k: v for k, v in repo.items() if k in IMAGE_KEYS}
    out["name"] = f"shiftlead node {name} (base)"
    if "build" in out:
        out["build"] = _reanchor(out["build"], repo_config_dir)
    for key in ("dockerFile", "context"):  # the legacy top-level pair
        v = out.get(key)
        if isinstance(v, str) and v and not os.path.isabs(v):
            out[key] = str((repo_config_dir / v).resolve())
    return out


def generate_node(
    repo: dict[str, Any], *, name: str, checkout: Path, config_dir: Path, node_dir: Path, link_dir: Path
) -> dict[str, Any]:
    """The node's container on the built base: the repo's definition with its image keys
    replaced by the generated Dockerfile, the person's parts out, shiftlead's in."""
    out: dict[str, Any] = {k: v for k, v in repo.items() if k not in DROPPED and k not in IMAGE_KEYS}
    out["name"] = f"shiftlead node {name}"
    out["build"] = {"dockerfile": str(config_dir / "Dockerfile"), "context": str(config_dir)}
    mounts: list[str] = []
    for m in repo.get("mounts") or []:
        t = _mount_target(m)
        if t:
            mounts.append(f"type=tmpfs,target={t}")  # the person's mount, stood in by nothing
    mounts.append(f"source={node_dir},target={INSIDE},type=bind")
    mounts.append(f"source={link_dir},target={INSIDE_LINK},type=bind")
    out["mounts"] = mounts
    out["workspaceMount"] = f"source={checkout},target={checkout},type=bind"
    out["workspaceFolder"] = str(checkout)
    out["init"] = True
    return out


def dockerfile_text(base_image: str, image_user: str, layers: list[tuple[str, str]] = ()) -> str:
    """One stage on the base: tmux as root, each machine layer installed root-owned (`layers`: where it
    goes and its file in the build context — the directory 0755, the file 0644, as the person's `sudo`
    line installs it on a machine, design §4.3 *A container node needs no sudo*), the `PATH_AO` link,
    then the image's own user back."""
    lines = [
        "# generated by shiftlead (`ao host up`): the repo's image plus what a host needs. Not the repo's.",
        f"FROM {base_image}",
        "USER root",
        "COPY install-tmux.sh /tmp/shiftlead-install-tmux.sh",
        "RUN sh /tmp/shiftlead-install-tmux.sh && rm -f /tmp/shiftlead-install-tmux.sh",
    ]
    for dest, src in layers:
        tmp = f"/tmp/shiftlead-{src}"
        lines += [
            f"COPY {src} {tmp}",
            f"RUN install -d -o root -g root -m 0755 {os.path.dirname(dest)}"
            f" && install -o root -g root -m 0644 {tmp} {dest} && rm -f {tmp}",
        ]
    # `ao` on every shell's PATH, a login shell's included; a base image's own `ao` (a dangling link
    # too) is kept, and `ao doctor` on the node says so (design §4.4a, TD-998); `agent-cadence` by the same
    # rule, for agent-cadence's SessionStart line and git hook shims in a pinned repo (TD-1014)
    for link, name in ((PATH_AO, "ao"), (PATH_AGENT_CADENCE, "agent-cadence")):
        lines.append(
            f"RUN [ -e {link} ] || [ -L {link} ] || {{ install -d -o root -g root -m 0755"
            f" {os.path.dirname(link)} && ln -s {INSIDE_VENV}/bin/{name} {link}; }}"
        )
    if image_user:
        lines.append(f"USER {image_user}")
    return "\n".join(lines) + "\n"


def write_base(n: ContainerNode) -> dict[str, Any]:
    repo = read_definition(n.repo_config)
    out = generate_base(repo, name=n.name, repo_config_dir=n.repo_config.parent)
    n.config_dir.mkdir(parents=True, exist_ok=True)
    n.base_config.write_text(json.dumps(out, indent=2) + "\n")
    return out


def write_layers(config_dir: Path) -> list[tuple[str, str]]:
    """Each adapter's machine layer (`machine_layers`, §4.3's optional method) for this node — the hook
    the node's own, `INSIDE_VENV`'s — written into the build context as `layer-<n>.json`: where each
    goes and its file. A broken adapter's layer is left out, not the node."""
    out: list[tuple[str, str]] = []
    for old in config_dir.glob("layer-*.json"):
        old.unlink(missing_ok=True)
    for name in adapters.names():
        fn = getattr(adapters.get(name), "machine_layers", None)
        if fn is None:
            continue
        try:
            got = fn(f"{INSIDE_VENV}/bin/shiftlead-hook")
        except Exception:  # noqa: BLE001 — one adapter's layer never takes the node's build down
            log.exception("adapter %s: no machine layer for the node", name)
            continue
        for dest, text in got:
            src = f"layer-{len(out)}.json"
            (config_dir / src).write_text(text)
            out.append((dest, src))
    return out


def write_node(n: ContainerNode, image_user: str) -> dict[str, Any]:
    repo = read_definition(n.repo_config)
    out = generate_node(
        repo, name=n.name, checkout=n.devcontainer, config_dir=n.config_dir, node_dir=n.node_dir, link_dir=n.link_dir
    )
    n.config_dir.mkdir(parents=True, exist_ok=True)
    install = n.config_dir / "install-tmux.sh"
    install.write_text(INSTALL_TMUX)
    install.chmod(0o755)
    (n.config_dir / "Dockerfile").write_text(dockerfile_text(n.base_image, image_user, write_layers(n.config_dir)))
    n.config.write_text(json.dumps(out, indent=2) + "\n")
    return out


# -- the seam ----------------------------------------------------------------------------------------


@dataclass
class Runner:
    """Every external process `ao host` runs. `run` is the one method a fake replaces."""

    log: Callable[[str], None] = lambda line: print(line, file=sys.stderr)
    calls: list[list[str]] = field(default_factory=list)
    proc: subprocess.Popen[str] | None = None  # the process in flight, for `cancel`
    cancelled: bool = False

    def run(self, cmd: list[str], *, check: bool = True, stream: bool = False) -> subprocess.CompletedProcess[str]:
        """stdout is always captured (a result is read from it); `stream` lets stderr through to
        the terminal — a build's progress."""
        self.calls.append(list(cmd))
        if self.cancelled:
            raise ContainerError("cancelled")
        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=None if stream else subprocess.PIPE, text=True
        ) as proc:
            self.proc = proc
            out, err = proc.communicate()
            self.proc = None
        cp = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        if self.cancelled:
            raise ContainerError("cancelled")
        if check and cp.returncode != 0:
            err = (cp.stderr or "").strip().splitlines()[-1:] if cp.stderr else []
            raise ContainerError(f"{' '.join(cmd[:2])} failed ({cp.returncode})" + (f": {err[0]}" if err else ""))
        return cp

    def cancel(self) -> None:
        """Stop what is in flight: the home is stopping, or the node was forgotten. The thread
        running `run` returns at once with a refusal, and nothing further is started."""
        self.cancelled = True
        proc = self.proc
        if proc is not None:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.terminate()

    def devcontainer(self) -> str:
        """The devcontainer CLI on the home, or a refusal naming it."""
        found = shutil.which("devcontainer") or shutil.which(
            "devcontainer", path=str(Path("~/.npm-global/bin").expanduser())
        )
        if not found:
            raise ContainerError("the devcontainer CLI is not on the home: `npm install -g @devcontainers/cli`")
        return found


# -- up, provision, start ----------------------------------------------------------------------------


def container_id(r: Runner, name: str, *, must_answer: bool = False) -> str | None:
    """The one container carrying our id label, running or not. A docker that does not answer reads as none, but
    with `must_answer` is an error: `up` builds an image on that word (TD-3539)."""
    cp = r.run(["docker", "ps", "-aq", "--filter", f"label={ID_LABEL}={name}"], check=must_answer)
    ids = (cp.stdout or "").split()
    return ids[0] if ids else None


def container_name(r: Runner, cid: str) -> str:
    """docker's own name for the container (what VS Code's *attach to running container* takes)."""
    cp = r.run(["docker", "inspect", "-f", "{{.Name}}", cid], check=False)
    return (cp.stdout or "").strip().lstrip("/") if cp.returncode == 0 else ""


def container_state(r: Runner, cid: str) -> str:
    cp = r.run(["docker", "inspect", "-f", "{{.State.Status}}", cid], check=False)
    return (cp.stdout or "").strip() if cp.returncode == 0 else "gone"


def build_base(n: ContainerNode, r: Runner, *, rebuild: bool = False) -> str:
    """`devcontainer build` on the repo's image definition, tagged as the node's base; returns the
    image's own user (for the generated Dockerfile to restore after its root step)."""
    cli = r.devcontainer()
    write_base(n)
    cmd = [
        cli,
        "build",
        "--workspace-folder",
        str(n.devcontainer),
        "--config",
        str(n.base_config),
        "--image-name",
        n.base_image,
    ]
    if rebuild:
        cmd.append("--no-cache")
    r.log(f"devcontainer build of {n.name}'s image ({'no cache' if rebuild else 'cached'}) …")
    cp = r.run(cmd, check=False, stream=True)
    result = _last_json(cp.stdout or "")
    if cp.returncode != 0 or result.get("outcome") != "success":
        detail = result.get("message") or (cp.stderr or "").strip().splitlines()[-1:] or [f"exit {cp.returncode}"]
        raise ContainerError(
            f"devcontainer build failed for {n.name}: {detail if isinstance(detail, str) else detail[0]}"
        )
    cp = r.run(["docker", "inspect", "-f", "{{.Config.User}}", n.base_image], check=False)
    return (cp.stdout or "").strip() if cp.returncode == 0 else ""


def up(n: ContainerNode, r: Runner, *, rebuild: bool = False) -> dict[str, Any]:
    """A container that exists is started as it is, and nothing is built: `devcontainer up` never puts a
    new image under a container it finds, so a build for one is wasted, and its context is the whole
    checkout (TD-3539). With none, the base is built, then `devcontainer up` makes the container from the
    node's definition under our id label. `rebuild` removes the one there is and builds both without
    cache."""
    cli = r.devcontainer()
    # `devcontainer up` needs the node's generated definition to read, so a node that has lost it is built.
    existing = not rebuild and n.config.is_file() and container_id(r, n.name, must_answer=True) is not None
    if not existing:
        write_node(n, build_base(n, r, rebuild=rebuild))
    n.link_dir.mkdir(parents=True, exist_ok=True)
    (n.node_dir / "home").mkdir(parents=True, exist_ok=True)
    cmd = [
        cli,
        "up",
        "--workspace-folder",
        str(n.devcontainer),
        "--config",
        str(n.config),
        "--id-label",
        f"{ID_LABEL}={n.name}",
    ]
    if rebuild:
        cmd += ["--remove-existing-container", "--build-no-cache"]
        (n.node_dir / "home" / "agent.pid").unlink(missing_ok=True)  # the old container's, not the new one's
    if existing:
        cmd.append("--expect-existing-container")  # gone since it was asked: an error, never an unbuilt base
    how = "rebuild" if rebuild else "the container it has, no build" if existing else "a new container"
    r.log(f"devcontainer up ({how}) for {n.name} …")
    cp = r.run(cmd, check=False, stream=True)
    result = _last_json(cp.stdout or "")
    if cp.returncode != 0 or result.get("outcome") != "success":
        detail = result.get("message") or (cp.stderr or "").strip().splitlines()[-1:] or [f"exit {cp.returncode}"]
        why = detail if isinstance(detail, str) else detail[0]
        if "Command failed" in why:
            # the repo's own lifecycle command died inside the node: its output is above, and the
            # usual cause is a path hardcoded to where the repo's VS Code container mounts it
            why += (
                f" — a lifecycle command of {n.repo_config} failed inside the node (its output is above); "
                f"the checkout is at {n.devcontainer} inside, the same path as here, and a script that assumes "
                "another path is the repo's part to re-point (TD-057)"
            )
        raise ContainerError(f"devcontainer up failed for {n.name}: {why}")
    return result


def _last_json(text: str) -> dict[str, Any]:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
                return d if isinstance(d, dict) else {}
            except ValueError:
                continue
    return {}


def exec_cmd(
    cid: str,
    user: str,
    *args: str,
    env_file: Path | None = None,
    detach: bool = False,
    env: dict[str, str] | None = None,
) -> list[str]:
    cmd = ["docker", "exec"]
    if detach:
        cmd.append("-d")
    cmd += ["-u", user, "-e", f"SHIFTLEAD_HOME={INSIDE_HOME}"]
    for k, v in (env or {}).items():
        cmd += ["-e", f"{k}={v}"]
    if env_file is not None and env_file.is_file():
        cmd += ["--env-file", str(env_file)]
    return [*cmd, cid, *args]


BUILD_ENV = "SHIFTLEAD_BUILD"  # what the agent inside was started on; it says so in its `hello`
BUILDFILE = f"{INSIDE_HOME}/agent.build"  # the same, beside the pidfile: read from the home with no docker


def build_id(wheel: Path) -> str:
    """A build's name: the first 12 hex of the wheel's sha256. Every promote writes
    `shiftlead-0.0.1-…whl` again, so neither the file name nor the version tells two builds apart."""
    return hashlib.sha256(wheel.read_bytes()).hexdigest()[:12]


_home_build: tuple[tuple[str, int, int], str] | None = None  # (path, mtime_ns, size) → its build


def home_build() -> str:
    """The build the home would provision a node with now, or "" when it has no wheel yet. Asked
    on every tick for every linked container node, so the hash is kept until the wheel changes."""
    global _home_build
    try:
        wheel = newest_wheel()
        st = wheel.stat()
        key = (str(wheel), st.st_mtime_ns, st.st_size)
        if _home_build is None or _home_build[0] != key:
            _home_build = (key, build_id(wheel))
        return _home_build[1]
    except (ContainerError, OSError):
        return ""


def newest_wheel() -> Path:
    wheels = sorted(paths.home().joinpath("wheels").glob("shiftlead-*.whl"), key=lambda p: p.stat().st_mtime)
    if not wheels:
        raise ContainerError(
            f"no wheel under {paths.home() / 'wheels'}: the promote writes one (`ao service install`, TD-062) — "
            "promote first, then `ao host up`"
        )
    return wheels[-1]


def check_image(n: ContainerNode, r: Runner, cid: str, user: str) -> None:
    """What the image must supply, refused by name: Python 3.12+, and the remote user carrying
    the person's uid (the node's volume is theirs to write on both sides)."""
    cp = r.run(
        exec_cmd(cid, user, "python3", "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"), check=False
    )
    parts = (cp.stdout or "").split()
    ver = tuple(int(x) for x in parts[:2]) if len(parts) >= 2 and all(x.isdigit() for x in parts[:2]) else None
    if cp.returncode != 0 or ver is None:
        raise ContainerError(
            f"the image of {n.name} has no python3: the agent needs Python {'.'.join(map(str, MIN_PYTHON))}+"
        )
    if ver < MIN_PYTHON:
        raise ContainerError(
            f"the image of {n.name} has Python {ver[0]}.{ver[1]}: the agent needs {'.'.join(map(str, MIN_PYTHON))}+"
        )
    cp = r.run(exec_cmd(cid, user, "id", "-u"), check=False)
    uid = (cp.stdout or "").strip()
    mine = str(os.getuid())
    if uid != mine:
        raise ContainerError(
            f"the container's user {user} is uid {uid or '?'} and you are {mine}: pin it in the repo's Dockerfile "
            f"(`useradd --uid {mine} …`) so what it writes on the node's volume is yours"
        )
    cp = r.run(exec_cmd(cid, user, "sh", "-c", "command -v tmux"), check=False)
    if cp.returncode != 0:
        raise ContainerError(
            f"no tmux in {n.name} after the build: shiftlead's feature did not install it (see the build log)"
        )


def provision(n: ContainerNode, r: Runner, cid: str, user: str, *, out: dict[str, Any] | None = None) -> Path:
    """The agent onto the node's volume at the home's version, and the node's own configuration. After the cut-over
    what was done to the node's `logins.yml` is logged and, given `out`, kept there as `logins`."""
    wheel = newest_wheel()
    wheels = n.node_dir / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    dest = wheels / wheel.name
    if not dest.exists() or build_id(dest) != build_id(wheel):  # by content: two builds may weigh the same
        shutil.copy2(wheel, dest)
    r.log(f"installing {wheel.name} into {INSIDE_VENV} …")
    r.run(exec_cmd(cid, user, "sh", "-c", f"test -x {INSIDE_VENV}/bin/python || python3 -m venv {INSIDE_VENV}"))
    # Two installs: the first brings the dependencies, the second replaces shiftlead itself even at
    # the same version — pip never reinstalls a same-version wheel on its own, and shiftlead's
    # version does not change per promote (Sonnet review, 2026-09-17: a re-promoted node kept its
    # old code).
    r.run(exec_cmd(cid, user, f"{INSIDE_VENV}/bin/pip", "install", "-q", "--upgrade", f"{INSIDE_WHEELS}/{wheel.name}"))
    r.run(
        exec_cmd(
            cid,
            user,
            f"{INSIDE_VENV}/bin/pip",
            "install",
            "-q",
            "--force-reinstall",
            "--no-deps",
            f"{INSIDE_WHEELS}/{wheel.name}",
        )
    )
    added = write_node_config(n)
    if added is not None:
        for line in [*(f"login {lk} added to {n.name}, not signed in" for lk in added["added"]), *added["passed"]]:
            r.log(line)
        if out is not None:
            out["logins"] = added
    ship_cadence(n, r, cid, user)
    if n.env_file.is_file():
        cp = r.run(exec_cmd(cid, user, "sh", "-c", "command -v gh", env_file=n.env_file), check=False)
        if cp.returncode == 0:
            r.run(exec_cmd(cid, user, "gh", "auth", "setup-git", env_file=n.env_file), check=False)
    return dest


# into the launcher's cache inside, as the container's user: `$1` the shipped tree, `$2` its commit.
# The launcher takes a tree under `trees/<commit>` as made and never fetches it (§4.4a, TD-1014).
CADENCE_INTO_CACHE = """set -e
d="${XDG_CACHE_HOME:-$HOME/.cache}/agent-cadence/trees"
[ -d "$d/$2" ] && exit 0
mkdir -p "$d"
if [ -e "$d/.ship-$2" ]; then chmod -R u+w "$d/.ship-$2"; rm -rf "$d/.ship-$2"; fi
cp -a "$1" "$d/.ship-$2"
mv "$d/.ship-$2" "$d/$2"
"""


def ship_cadence(n: ContainerNode, r: Runner, cid: str, user: str) -> str | None:
    """The pinned agent-cadence tree of the node's checkout, shipped beside the wheel (§4.4a, TD-1014): a
    container has no network path to a private agent-cadence and no lasting cache, so the home resolves the
    pin, copies the tree to `~/.shiftlead/nodes/<name>/cadence/<commit>/` and from there into the
    container's own launcher cache. The commit shipped, or None: a checkout that pins nothing ships
    nothing, and a pin the home cannot resolve is said by name and leaves the repo unserved on the node."""
    if not cadence.pinned(n.devcontainer):
        return None
    payload, why = cadence.tree(n.devcontainer)
    try:
        ref = (cadence.pin(n.devcontainer) or ("", ""))[1]
    except cadence.PinError as e:
        ref, why = "", str(e)
    from sessionorc import agent_cadence as launcher

    src = Path(launcher.cache_dir()) / "trees" / ref
    if payload is None or not ref or not src.is_dir():
        r.log(f"agent-cadence's pin in {n.devcontainer} does not resolve here — {why or f'no tree at {src}'}; "
              f"{n.name} reads it unserved until it does")  # fmt: skip
        return None
    dest = n.node_dir / "cadence" / ref
    if not dest.is_dir():
        r.log(f"shipping agent-cadence {ref[:7]} to {n.name} …")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".ship-{ref}-{os.getpid()}")
        try:
            shutil.copytree(src, tmp, symlinks=True)
            tmp.rename(dest)
        except OSError as e:  # a full disk: nothing half-copied left, and the repo is said unserved
            _remove_tree(tmp)
            r.log(f"agent-cadence {ref[:7]} could not be shipped to {n.name} — {e}; {n.name} reads it unserved")
            return None
    # the agent's own environment (its env file), so the cache written is the one its launcher reads
    cmd = exec_cmd(cid, user, "sh", "-c", CADENCE_INTO_CACHE, "sh", f"{INSIDE_CADENCE}/{ref}", ref, env_file=n.env_file)
    if r.run(cmd, check=False).returncode != 0:
        r.log(f"agent-cadence {ref[:7]} could not be put in {n.name}'s cache; {n.name} reads it unserved")
        return None
    return ref


def _remove_tree(path: Path) -> None:
    """`path` removed though it holds an agent-cadence tree, whose directories are read-only (`0555`, as the
    launcher leaves them): each made writable first, as the launcher's own `_remove` does."""
    if not path.exists():
        return
    for d, dirs, _files in os.walk(path):
        for name in dirs:
            with contextlib.suppress(OSError):
                if not os.path.islink(os.path.join(d, name)):
                    os.chmod(os.path.join(d, name), 0o755)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o755)
    shutil.rmtree(path, ignore_errors=True)


def write_node_config(n: ContainerNode) -> dict[str, Any] | None:
    """The node's `hosts.yml` and, before the cut-over, `profiles.yml` under `/shiftlead/home`: it is a node of this
    home, dials the mounted link socket, and runs the home's profiles with each `config_dir` under
    `/shiftlead/profiles/<profile>/` — logged in once by hand inside, and kept. After the cut-over no profile is
    written, and the node's `logins.yml` gains each login its lists name that it lacks (`node_logins`), whose result
    is returned; before it, None."""
    home_dir = n.node_dir / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    local = {"name": n.name, "vscode_host": n.name}
    if n.identity in identity.MODES:  # a word that is no mode is left out: the node reads its default, never `off`
        local["identity"] = n.identity
    if n.person is False:  # the node's own first line (§4.4a); the home's check is the one that counts
        local["person"] = False
    (home_dir / "hosts.yml").write_text(
        yaml.safe_dump(
            {
                "local": local,
                "home": hosts.local_host().name,
                "link": {"socket": f"{INSIDE_LINK}/link.sock"},
            },
            sort_keys=False,
        )
    )
    if teamstore.first_shape_off():  # the marker, or where settings.yml does not read the home's last reading of it
        (n.node_dir / "profiles").mkdir(exist_ok=True)
        if (settings := settings_mod.read()) is None:
            return {"added": [], "passed": [f"no login added to {n.name}: settings.yml cannot be read"]}
        return node_logins(n, settings)
    src = paths.home() / "profiles.yml"
    try:
        doc = yamltext.load(src.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        doc = {}
    profiles = doc.get("profiles") if isinstance(doc, dict) and isinstance(doc.get("profiles"), dict) else {}
    out_profiles = {}
    for pname, spec in profiles.items():
        if not isinstance(spec, dict):
            continue
        s = dict(spec)
        s["config_dir"] = f"{INSIDE_PROFILES}/{pname}"
        out_profiles[pname] = s
    node_doc = {"profiles": out_profiles}
    if isinstance(doc, dict) and doc.get("default"):
        node_doc["default"] = doc["default"]
    (home_dir / "profiles.yml").write_text(yaml.safe_dump(node_doc, sort_keys=False))
    (n.node_dir / "profiles").mkdir(exist_ok=True)
    return None


def listed_on(doc: dict[str, Any], node: str) -> list[str]:
    """Each login the lists of what runs on `node` name, once, in order (§4.2b *On a node*, §4.9e *A container node's
    `logins.yml`*): each switched team on that host, its list, by team name; then the built-in set of each such
    team's repo."""
    teams = builtinstore.host_teams(doc, node, hosts.local_host().name)
    out = [lk for team in teams for lk in builtinstore.team_logins(doc, team)]
    sets = builtinstore.sets(doc)
    for name in builtinstore.host_sets(doc, teams):
        out += sets[name]["logins"]
    return list(dict.fromkeys(out))


def node_logins(n: ContainerNode, doc: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 — TD-3728
    """After the cut-over, the node's `logins.yml` gains each login `listed_on` it that it lacks (§4.9e *A container
    node's `logins.yml`*, TD-2070): under the home's key, with the home login's `account` key and `billing`, its
    folder `/shiftlead/profiles/<name>`, not signed in. It removes and changes none it has. A node with no file is
    given an empty one first, as a host made after the switch-over starts. Passed over, each with a line: a login
    whose bare name another tool's login on the node has, live or forgotten (`logins.name_holder`), one forgotten on
    the node under the same key, whose take-back is the node's own, and none the home holds, whose account it cannot
    copy. `{added: [keys], passed: [lines]}`."""
    node_home = n.node_dir / "home"
    passed: list[str] = []
    try:
        home_data = logins.load() or logins.empty()
        if not logins.switched(node_home):
            logins.save(logins.empty(), "made by ao host up", home=node_home)
    except logins.LoginError as e:
        return {"added": [], "passed": [f"no login added to {n.name}: {e}"]}
    added: list[str] = []

    def change(data: dict[str, Any]) -> str | None:
        for lk in listed_on(doc, n.name):
            if lk in data["logins"]:
                continue
            tool, name = logins.split(lk)
            if lk in data["forgotten"]:
                passed.append(f"{lk} is forgotten on {n.name}: take it back there to use it")
                continue
            if (held := logins.name_holder(data, tool, name)) is not None:
                passed.append(
                    f"{name} is {held[0]}'s name on this node: a login's name is unique on its host, so list another "
                    "login for the team"
                )
                continue
            src = home_data["logins"].get(lk)
            if src is None:
                passed.append(f"{lk} is no login of {hosts.local_host().name}: nothing to copy to {n.name}")
                continue
            entry: dict[str, Any] = {"folder": f"{INSIDE_PROFILES}/{name}", "account": logins.account_of(lk, src)}
            if src.get("billing"):
                entry["billing"] = src["billing"]
            data["logins"][lk] = entry
            added.append(lk)
        return f"ao host up added {', '.join(added)}" if added else None

    try:
        logins.update(change, home=node_home)
        # readable by the container's user, as the home's `hosts.yml` beside it is: `save` writes through a 0600 temp
        logins.path(node_home).chmod(0o644)
    except logins.LoginError as e:
        return {"added": [], "passed": [f"no login added to {n.name}: {e}"]}
    return {"added": added, "passed": passed}


def agent_pid(r: Runner, cid: str, user: str) -> int | None:
    """The pid behind the node's pidfile, if it is alive in the container *and* is the agent — a
    pidfile on the volume outlives the container, and a fresh pid namespace reuses low numbers."""
    script = f"p=$(cat {PIDFILE} 2>/dev/null) && kill -0 $p && grep -q shiftlead-agent /proc/$p/cmdline && echo $p"
    cp = r.run(exec_cmd(cid, user, "sh", "-c", script), check=False)
    out = (cp.stdout or "").strip()
    return int(out) if out.isdigit() else None


def start_agent(n: ContainerNode, r: Runner, cid: str, user: str) -> None:
    """`docker exec -d` of the agent, detached, with a pidfile and its log under the node's home —
    the whole of the contract systemd gives the home's own agent."""
    # The build it is started on rides in its environment — it tells the home in its `hello`, and
    # the home re-provisions a node that is behind (a promote changes no protocol number) — and
    # sits beside the pidfile for `host_up`, which reads it from the home with no docker.
    build = node_build(n)
    script = (
        f"echo $$ > {PIDFILE}; echo {build} > {BUILDFILE}; "
        f"exec {INSIDE_VENV}/bin/shiftlead-agent serve >> {AGENT_LOG} 2>&1"
    )
    r.run(exec_cmd(cid, user, "sh", "-c", script, env_file=n.env_file, detach=True, env={BUILD_ENV: build}))


def node_build(n: ContainerNode) -> str:
    """The build on the node's volume: what `provision` last installed there."""
    wheels = sorted((n.node_dir / "wheels").glob("shiftlead-*.whl"), key=lambda p: p.stat().st_mtime)
    return build_id(wheels[-1]) if wheels else ""


def running_build(n: ContainerNode) -> str:
    """The build the agent inside says it was started on ("" for one started before this existed)."""
    try:
        return (n.node_dir / "home" / "agent.build").read_text().strip()
    except OSError:
        return ""


def stop_agent(r: Runner, cid: str, user: str) -> None:
    """Stop the agent inside, by its pidfile, and wait for it to go. The sessions live in tmux and survive it. Stopping
    an agent that is not running does nothing, so a second stop is the first's."""
    # Two agents under one pidfile is the failure to rule out: wait for the old one to go (it stops
    # in under a second since TD-058), and take it down hard if it has not. Every promote drives
    # every container node through here (review of PR #225), and so does the switch-over's window
    # (design §4.9e step 3, TD-2072).
    stop = (
        f"p=$(cat {PIDFILE} 2>/dev/null) && kill $p; i=0; "
        'while [ -n "$p" ] && kill -0 $p 2>/dev/null && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done; '
        '[ -n "$p" ] && kill -9 $p 2>/dev/null; true'
    )
    r.run(exec_cmd(cid, user, "sh", "-c", stop), check=False)


def restart_agent(n: ContainerNode, r: Runner, cid: str, user: str) -> None:
    """Stop the agent inside and start it on what is installed now — only once the old one is gone.
    The sessions live in tmux and survive it, as they survive a promote at the home."""
    stop_agent(r, cid, user)
    start_agent(n, r, cid, user)


def person_unsaid(name: str) -> str | None:
    """Why `ao host up|rebuild` refuses `name` (design §4.4a *A node that carries no person*, TD-2537): its container
    entry says neither `person: false` nor `person: true`. The choice is made once, in the open — `ao host up` brings
    an entry up and never writes one. The person's command asks; the home's own mending of a node it already runs does
    not, and reads such an entry as carrying a person. None when the entry says which, or is no container node (the
    command's own refusal names that)."""
    n = container_nodes().get(name)
    if n is None or n.person is not None:
        return None
    return (
        f"{name}'s entry in {hosts.hosts_file()} says neither `person: false` nor `person: true`: say which — "
        f"`nodes: {{{name}: {{person: false, container: …}}}}` for a node that holds only agents, so a call there "
        "with no caller is refused rather than taken as you (design §4.4a *A node that carries no person*)"
    )


UNSAID_LEFT = "entry says neither `person: false` nor `person: true`, never provisioned — left alone until `ao host up`"


def unsaid_and_new(n: ContainerNode) -> bool:
    """Whether the home's supervisor leaves `n` alone (design §4.4a *A node that carries no person*, review of #5262):
    its entry says neither `person: false` nor `person: true`, and the home never provisioned it — no `hosts.yml` under
    its node directory. Such an entry is brought up only by the person's `ao host up`, which asks; a node the home
    already runs is mended as before."""
    return n.person is None and not (n.node_dir / "home" / "hosts.yml").is_file()


def host_up(name: str, r: Runner | None = None, *, rebuild: bool = False) -> dict[str, Any]:
    """`ao host up <name>` (and `rebuild`): from nothing to an agent inside dialing the home."""
    r = r or Runner()
    n = node(name)
    result = up(n, r, rebuild=rebuild)
    cid = str(result.get("containerId") or container_id(r, name) or "")
    if not cid:
        raise ContainerError(f"devcontainer up reported success but no container carries {ID_LABEL}={name}")
    user = str(result.get("remoteUser") or "root")
    check_image(n, r, cid, user)
    node_hosts = n.node_dir / "home" / "hosts.yml"
    config_was = node_hosts.read_text(encoding="utf-8") if node_hosts.is_file() else None
    told: dict[str, Any] = {}
    wheel = provision(n, r, cid, user, out=told)
    reconfigured = config_was is not None and node_hosts.read_text(encoding="utf-8") != config_was
    pid = agent_pid(r, cid, user)
    restarted = False
    if pid is None:
        start_agent(n, r, cid, user)
        r.log(f"agent started in {name}; its log is {n.node_dir / 'home' / 'agent.log'}")
    elif running_build(n) != build_id(wheel):
        # provisioned past what is running: a process keeps the code it loaded, so it is restarted
        was = running_build(n) or "unknown"
        r.log(f"agent in {name} (pid {pid}) runs build {was}; restarting it on {build_id(wheel)}")
        restart_agent(n, r, cid, user)
        restarted = True
    elif reconfigured:
        # the agent reads its `hosts.yml` once, at start: a changed entry at the home (the identity
        # mode) is not in force until it is restarted
        r.log(f"agent in {name} (pid {pid}) runs on a configuration that has changed; restarting it")
        restart_agent(n, r, cid, user)
        restarted = True
    else:
        r.log(f"agent already running in {name} (pid {pid}) on build {build_id(wheel)}")
    return {
        "node": name,
        "container": cid,
        "user": user,
        "wheel": wheel.name,
        "started": pid is None,
        "restarted": restarted,
        "build": build_id(wheel),
        "pid": pid,
        **told,  # after the cut-over, `logins`: what was added to the node's logins.yml and what was passed over
    }


def host_status(name: str, r: Runner | None = None) -> dict[str, Any]:
    r = r or Runner()
    n = node(name)
    cid = container_id(r, name)
    out: dict[str, Any] = {
        "node": name,
        "devcontainer": str(n.devcontainer),
        "container": cid,
        "state": None,
        "pid": None,
        # what the agent inside was started on, and what this home would provision now
        "build": {"running": running_build(n), "home": home_build()},
    }
    if cid:
        out["state"] = container_state(r, cid)
        if out["state"] == "running":
            user = _remote_user(n)
            out["user"] = user
            out["pid"] = agent_pid(r, cid, user)
            out["reach"] = reach(n, cid, user, container_name(r, cid))
    return out


def observe_reach(n: ContainerNode, r: Runner) -> dict[str, str] | None:
    """`reach` for a node that is running now, else None — what the home records on the link when
    the node dials in (3c.5): three docker calls, once per hello, off the link."""
    cid = container_id(r, n.name)
    if not cid or container_state(r, cid) != "running":
        return None
    return reach(n, cid, _remote_user(n), container_name(r, cid))


def attach_argv_in(road: TerminalRoad, session: str, *, features: tuple[str, ...] = ()) -> list[str]:
    """`ao focus`'s command for a session inside a container node (§4.4a "Reach"): the node's road into it
    (`terminal_road`), then the very `tmux attach` a local session gets — the node's tmux server is the default one
    of that user inside."""
    return [*road.attach, *tmux_attach_argv(session, features=features)]


class TerminalRoad(NamedTuple):
    """The command that goes before `tmux` for a container node's session (design §4.6 *Which node is a machine
    node*): `attach` with a terminal and `run` without one, and the environment both run in (None: the caller's)."""

    attach: list[str]
    run: list[str]
    env: dict[str, str] | None


def terminal_road(reach: Mapping[str, Any]) -> TerminalRoad | None:
    """How a container node's terminal and the commands beside it are run, from the node's reach: the one place that
    reads `reach.container` (design §4.6). None for a reach that gives no road. `docker exec` today; a sandbox's
    `sbx exec` is TD-3878's to add here."""
    cid = reach.get("container")
    if not cid:
        return None
    user = reach.get("user") or "root"
    return TerminalRoad(["docker", "exec", "-u", user, "-it", cid], ["docker", "exec", "-u", user, cid], None)


def unreached_words(host: str, link_state: Mapping[str, Any]) -> str:
    """Why a container node with no terminal to give has none yet (design §4.6): its link is down, or the home has not
    found its container. Both `ao focus` and the page's terminal say these."""
    if not link_state.get("up"):
        return f"{host} is not linked: {link_state.get('why') or 'no reason given'}"
    box = "sandbox" if hosts.nodes().get(host, {}).get("runtime") == "sbx" else "container"
    return f"the home has not found {host}'s {box} yet"


def no_road_words(host: str) -> str:
    """A reach `terminal_road` gives nothing for."""
    return f"runs on {host}: its reach gives no command for a terminal"


def _remote_user(n: ContainerNode) -> str:
    try:
        return str(read_definition(n.config).get("remoteUser") or "root")
    except ContainerError:
        return "root"


def reach(n: ContainerNode, cid: str, user: str, name: str = "") -> dict[str, str]:
    """How the node's sessions are reached (§4.4a "Reach"), derived from the entry and one docker
    look: what the Focus terminal and `ao focus` run (`container`, `user`), the same by hand
    (`terminal`), and the VS Code link — *attach to running container*, by docker's name for it,
    never the `dev-container+` form, which would open the person's own container from the repo's
    definition rather than this one."""
    out = {"container": cid, "user": user, "terminal": f"docker exec -u {user} -it {cid} tmux attach"}
    if name:
        out["name"] = name
        attached = json.dumps({"containerName": f"/{name}"}).encode().hex()
        # `vscode://vscode-remote/…` is the scheme a browser hands to VS Code, as the ssh link is
        # built (`ui.app.vscode_url`); bare `vscode-remote:` is VS Code's internal form and opens
        # nothing from a page (review of PR #216)
        out["vscode"] = f"vscode://vscode-remote/attached-container+{attached}{n.devcontainer}?windowId=_blank"
    return out


def live_on_node(records: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The home's records on node `name` that a rebuild or a forget would end (§4.4a, TD-316):
    every one not `exited` or `closed` — an idle session is a live tmux session all the same."""
    return [s for s in records if s.get("host") == name and not is_ended(s)]


def by_team(records: list[dict[str, Any]]) -> str:
    """`team ao-grind: a (working), b (idle); no team: c (idle)` — how a refusal names them."""
    groups: dict[str, list[str]] = {}
    for s in records:
        team = f"team {s['team']}" if s.get("team") else "no team"
        groups.setdefault(team, []).append(f"{s.get('name') or s['id']} ({s.get('state')})")
    return "; ".join(f"{k}: {', '.join(v)}" for k, v in sorted(groups.items()))


def host_forget(name: str, r: Runner | None = None, *, purge: bool = False) -> dict[str, Any]:
    """Remove the container, the link directory and the `nodes:` entry; keep the node's volume
    (its run logs, invariant 3) unless `purge`. Closing the host's records at the home is the
    agent's, over its RPC — the CLI asks for it after this."""
    r = r or Runner()
    n = node(name)
    cid = container_id(r, name)
    if cid:
        r.run(["docker", "rm", "-f", cid], check=False)
    shutil.rmtree(n.link_dir, ignore_errors=True)
    removed = remove_node_entry(hosts.hosts_file(), name)
    if purge:
        _remove_tree(n.node_dir)
    return {"node": name, "container": cid, "entry_removed": removed, "volume_kept": not purge}


def remove_node_entry(path: Path, name: str) -> bool:  # noqa: C901 — TD-3728
    """Take `nodes.<name>` out of hosts.yml by lines — the file is the person's, comments and all —
    and verify by parsing that exactly that key went. Refuse rather than rewrite when the shape
    is not one this understands."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    try:
        before = yamltext.load(text) if text.strip() else {}
    except yaml.YAMLError:
        return False  # a file that does not parse is not a shape this understands
    if not isinstance(before, dict) or name not in (before.get("nodes") or {}):
        return False
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i, cut = 0, False
    in_nodes = False
    while i < len(lines):
        line = lines[i]
        if re.match(r"^nodes\s*:", line):
            in_nodes = True
            out.append(line)
            i += 1
            continue
        if in_nodes and re.match(r"^\S", line):
            in_nodes = False
        if in_nodes and re.match(rf"^\s+(-\s+)?{re.escape(name)}\s*(:|#|$)", line):
            indent = len(line) - len(line.lstrip())
            i += 1
            while i < len(lines) and (lines[i].strip() == "" or len(lines[i]) - len(lines[i].lstrip()) > indent):
                i += 1
            cut = True
            continue
        out.append(line)
        i += 1
    new_text = "".join(out)
    try:
        after = yamltext.load(new_text) if new_text.strip() else {}
    except yaml.YAMLError:
        return False
    if isinstance(after, dict) and after.get("nodes") is None and "nodes" in after:
        after["nodes"] = {} if isinstance(before.get("nodes"), dict) else []  # the last entry went: `nodes:` alone
    expected = dict(before)
    nodes_before = before.get("nodes")
    if isinstance(nodes_before, dict):
        expected["nodes"] = {k: v for k, v in nodes_before.items() if k != name}
    elif isinstance(nodes_before, list):
        expected["nodes"] = [v for v in nodes_before if v != name]
    if not cut or after != expected:
        raise ContainerError(f"could not remove `nodes.{name}` from {path} cleanly: remove it by hand")
    path.write_text(new_text, encoding="utf-8")
    return True


# -- the promote's new step: the wheel ---------------------------------------------------------------


def write_wheel(
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None, *, keep: int = 3
) -> Path | None:
    """`ao service install` (the promote, TD-062) writes the wheel of what it installed to
    `~/.shiftlead/wheels/`, which is what a container node is provisioned from. From the source
    directory the install came from (`direct_url.json`), else from the index at the same version.
    Never fatal to the promote: None, and a line, when it cannot."""
    from importlib import metadata

    wheels = paths.home() / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    try:
        dist = metadata.distribution("shiftlead")
    except metadata.PackageNotFoundError:
        return None
    src: str | None = None
    raw = dist.read_text("direct_url.json")
    if raw:
        try:
            url = json.loads(raw).get("url", "")
        except ValueError:
            url = ""
        if url.startswith("file://") and Path(url[7:]).is_dir():
            src = url[7:]
    run = runner or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True))
    pip = [sys.executable, "-m", "pip"]
    cmd = (
        [*pip, "wheel", "--no-deps", "-q", "-w", str(wheels), src]
        if src
        else [*pip, "download", "--no-deps", "-q", "-d", str(wheels), f"shiftlead=={dist.version}"]
    )
    cp = run(cmd)
    if cp.returncode != 0:
        why = (cp.stderr or "").strip().splitlines()[-1:] or [f"exit {cp.returncode}"]
        print(f"[shiftlead] no wheel written for container nodes: {why[0]}", file=sys.stderr)
        return None
    built = sorted(wheels.glob("shiftlead-*.whl"), key=lambda p: p.stat().st_mtime)
    for old in built[:-keep]:
        old.unlink(missing_ok=True)
    return built[-1] if built else None


# -- the supervisor (design §4.4a "The home supervises it", step 3c.3) ------------------------------
#
# There is no systemd inside. The home's tick, for each container node whose link is down, asks
# three questions in order and acts on the first that is wrong: is the container running (gone or
# stopped: the same idempotent `up`, which builds only for one that is gone); is the agent inside
# (no live pid behind the pidfile: start it); did the link refuse it for protocol (the wheel is
# older than the home: re-provision and restart it). With backoff, and the answer on the card's
# overlay.

SUPERVISE_FIRST = 5.0  # seconds before the first retry after an action
SUPERVISE_MAX = 300.0  # a build that keeps failing is tried every five minutes, not every tick
SUPERVISE_GRACE = 30.0  # seconds a started agent gets to dial in before it is looked at again


WAITING = "agent running inside, waiting for it to dial in"


def decide(
    container_state: str | None, agent_alive: bool, link_why: str, *, volatile: bool = False, stale: bool = False
) -> tuple[str, str]:
    """What to do for a node whose link is down: `(action, doing)` — `up` (the container is gone
    or stopped), `start` (running, no agent), `provision` (the agent is there but the home refused
    its protocol), or `wait` (running, the agent alive, the link merely not up yet — and, for a
    `volatile` node, a container that is not running: the person stops it on purpose, §4.4a, and
    the home never starts a container it did not find running; an agent missing inside a running
    one is still started). A pure function over what the tick observed, so the suite pins every
    row. A paused container is the one state `up` cannot mend (`docker start` refuses it):
    `unpause`."""
    if container_state != "running" and volatile:
        what = "gone" if container_state in (None, "gone") else container_state
        return "wait", f"container {what} — volatile, left as the person left it"
    if container_state == "paused":
        return "unpause", "container paused — unpausing it"  # `up` cannot start a paused container
    if container_state != "running":
        what = "gone" if container_state in (None, "gone") else container_state
        return "up", f"container {what} — bringing it up"
    if not agent_alive:
        return "start", "agent not running inside — starting it"
    if stale or (link_why.startswith("refused:") and "protocol" in link_why):
        # behind the home: refused for its protocol, or linked and saying so in its `hello` (a
        # promote changes no protocol number, so a linked node can be many builds behind)
        return "provision", "agent inside is an older build — re-provisioning it"
    return "wait", WAITING


def running(n: ContainerNode, r: Runner) -> tuple[str, str] | None:
    """The node's container and remote user where its container runs, else None: no container, or one stopped or
    paused, has no agent to act on."""
    cid = container_id(r, n.name)
    if not cid or container_state(r, cid) != "running":
        return None
    return cid, _remote_user(n)


def observe(n: ContainerNode, r: Runner) -> tuple[str | None, bool, str]:
    """The three facts `decide` wants, from docker: container state, whether the agent's pid is
    alive inside, and the remote user (needed to act). Blocking; the agent calls it in a thread."""
    cid = container_id(r, n.name)
    if not cid:
        return None, False, ""
    state = container_state(r, cid)
    if state != "running":
        return state, False, ""
    user = _remote_user(n)
    return "running", agent_pid(r, cid, user) is not None, user


def act(n: ContainerNode, r: Runner, action: str, user: str) -> None:
    """Carry one decision out. `up` is `host_up` whole (idempotent: build, up, provision, start);
    the other two skip what stands."""
    if action == "up":
        host_up(n.name, r)
        return
    cid = container_id(r, n.name)
    if not cid:
        raise ContainerError(f"{n.name}: the container went away while acting")
    if action == "unpause":
        r.run(["docker", "unpause", cid])
        return
    user = user or _remote_user(n)
    if action == "provision":
        provision(n, r, cid, user)
        restart_agent(n, r, cid, user)
        return
    start_agent(n, r, cid, user)
