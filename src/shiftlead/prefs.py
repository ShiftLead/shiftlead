"""The director's preference layers (design §4.9b *The director answers what is passed up to it*: *Preferences, in
layers*, *Its first read*, *A level the person sets*; TD-657, TD-662).

Three files, read in this order, the most specific last: the package's `briefs/preferences.md`; the person's own,
their agent-cadence layer's `shiftlead/preferences.md` (`layers.preferences`, from their own layer alone, TD-1016);
and each registered repo's `.shiftlead/preferences.md` in the home's checkout of it. `ao prefs`, the Settings page's
**Director** card, the director's fill and the *answered for you* row's **Open file** all read them here."""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sessionorc import brief as brief_mod
from sessionorc import hosts, prefs_groom
from shiftlead import layers

PACKAGE = Path(__file__).parent / "briefs" / brief_mod.PREFS_FILE
REPO_REL = ".shiftlead/preferences.md"
GIT_TIMEOUT = 10.0
# how a director cites each layer (§4.9b *Its first read*: *preferences (person) § Spending*)
CITE_PACKAGE = "preferences (package)"
CITE_PERSON = "preferences (person)"


@dataclass
class Layer:
    """One layer as it is listed: `who` (`package`, `yours` or a repo's name), `path` (None for *yours* with no layer
    set), whether the file `exists`, and `note`: why there is no path, or the layer clone's state (*not pushed*,
    *behind*) and its last commit's date."""

    who: str
    path: Path | None
    exists: bool
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "who": self.who,
            "path": str(self.path) if self.path else None,
            "exists": self.exists,
            "note": self.note,
        }


def registered() -> list[Path]:
    """The home's registered checkouts on this host (§5 *Repos*); none when the registry cannot be read."""
    from sessionorc import hosts

    try:
        return [Path(r) for r in hosts.local_host().repos()]
    except (OSError, ValueError):
        return []


def own(roots: Iterable[Path | str] | None = None) -> tuple[Path | None, str]:
    """Where the person's own preferences are, written or not: `(path, "")` — the file `layers.preferences` finds,
    else the place it would have in the last own layer — or `(None, why)` with no own layer (`layers.NO_LAYER`), no
    agent-cadence to list one (`layers.NO_SOURCE`), or a listing that failed (its words)."""
    got = list(roots) if roots is not None else registered()
    try:
        found = layers.preferences(got)
        if found is not None:
            return found, ""
        mine = [layer for layer in layers.listing(None, layers.source_of(got)) if layer.own]
    except layers.NoSource:
        return None, layers.NO_SOURCE
    except layers.ListingError as e:
        return None, str(e)
    if not mine:
        return None, layers.NO_LAYER
    return layers.path_of(mine[-1], brief_mod.PREFS_FILE), ""


def home_target() -> dict[str, str]:
    """`{target}`, the person's preferences file as this machine's layers name it, for a `prefs_*` call. `{}` with no
    layer of theirs, and at a node: the home reads the path on its own disk, so a node's names nothing there (§4.9b
    *Grown and groomed*)."""
    if hosts.is_node():
        return {}
    mine, _why = own()
    return {"target": str(mine)} if mine is not None else {}


def own_spec(roots: Iterable[Path | str] | None = None) -> dict[str, Any]:
    """The director's `{my_preferences}` slot (`brief.own_file`, §4.9b *Its first read*, TD-662): `{own: path}` where
    the person's layer is set, `{own: None}` with none set, and `{own: None, why: <words>}` where the layers were not
    read — no agent-cadence to list them, or a listing that failed, in its words — which the fill names in the
    preferences' place, never as none written (§4.8 *A listing that fails*). The director's record carries it on its
    `seat` as `prefs`, so the stage pass writes an ended record again when it no longer reads so
    (`stage_seats.write_director`)."""
    mine, why = own(roots)
    if mine is not None:
        return {"own": str(mine)}
    return {"own": None} if why == layers.NO_LAYER else {"own": None, "why": why}


def _git(root: Path, *args: str) -> str | None:
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return cp.stdout.strip() if cp.returncode == 0 else None


def clone_state(path: Path) -> str:
    """The layer clone's state for the Director card and `ao prefs` (§4.9b *Grown and groomed*): the file's last
    commit date, and *n not pushed* / *n behind* against its upstream as the clone last fetched it — read, never
    fetched; `""` where none of it reads."""
    root = path.parent.parent
    words = []
    if last := _git(root, "log", "-1", "--format=%cs", "--", str(path)):
        words.append(f"last committed {last}")
    ahead, behind = _git(root, "rev-list", "--count", "@{u}..HEAD"), _git(root, "rev-list", "--count", "HEAD..@{u}")
    if ahead and ahead != "0":
        words.append(f"{ahead} not pushed")
    if behind and behind != "0":
        words.append(f"{behind} behind")
    return ", ".join(words)


def listing(roots: Iterable[Path | str] | None = None) -> list[Layer]:
    """The layers in the order the director reads them (§4.7 `ao prefs`): the package's, yours, then each registered
    repo's `.shiftlead/preferences.md`, `exists` False where it is not written."""
    got = [Path(r) for r in roots] if roots is not None else registered()
    out = [Layer("package", PACKAGE, PACKAGE.is_file())]
    mine, why = own(got)
    if mine is None:
        out.append(Layer("yours", None, False, why))
    else:
        out.append(Layer("yours", mine, mine.is_file(), clone_state(mine) if mine.is_file() else ""))
    for root in got:
        path = root / REPO_REL
        out.append(Layer(root.name, path, path.is_file()))
    return out


def source_file(source: Any, roots: Iterable[Path | str] | None = None) -> str | None:
    """The preferences file a director's `--source` cites, for the *answered for you* row's **Open file** (§4.5a):
    *preferences (package)* the package's, *preferences (person)* the person's own (where their layer is set), and
    *<repo>/.shiftlead/preferences.md* that file in the home's checkout of the repo; None for any other source."""
    if not isinstance(source, str):
        return None
    head = source.split("§", 1)[0].strip()
    if head.startswith(CITE_PACKAGE):
        return str(PACKAGE)
    if head.startswith(CITE_PERSON):
        mine, _why = own(roots)
        return str(mine) if mine is not None else None
    if head.endswith(REPO_REL):
        repo = head[: -len(REPO_REL)].rstrip("/").split("/")[-1]
        for root in [Path(r) for r in roots] if roots is not None else registered():
            if root.name == repo:
                return str(root / REPO_REL)
    return None


def interview_prompt() -> str:
    """`interview.md` filled (§4.9b *The interview*): `{layers}` each layer's path and text as it stands, and
    `{gaps}` the gaps the last groom pass named — the `--why` of the director's proposal standing, else of its last
    one concluded; an interview's proposal is no pass and names no gaps (review of #5163, finding 3)."""
    text = (Path(__file__).parent / "briefs" / "interview.md").read_text(encoding="utf-8")
    parts = []
    for layer in listing():
        head = f"### {layer.who}: {layer.path or layer.note}"
        if layer.path is not None and layer.exists:
            try:
                body = layer.path.read_text(encoding="utf-8").strip() or "(empty)"
            except OSError as e:
                body = f"(not read: {e})"
        else:
            body = "(none written)" if layer.path is not None else "(none)"
        parts.append(f"{head}\n\n{body}")
    state = prefs_groom.read()
    standing = state.get("proposal")
    why = (standing.get("why") if isinstance(standing, dict) and standing.get("director") else None) or state.get(
        "last_why"
    )
    gaps = why or "none named yet: the director has not groomed your preferences — take the package's headings"
    return text.replace("{layers}", "\n\n".join(parts)).replace("{gaps}", gaps)
