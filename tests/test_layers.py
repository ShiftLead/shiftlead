"""The person's own additions from their agent-cadence layer (design §4.8 *The person's own additions*, TD-1016):
the listing, the reads (one's own from its working tree, a followed layer at its pin), the `{person}` slot under
*Your own rules*, and a replay's reading of a layer file."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_stage_start import WHICH_WINS

from sessionorc import brief as brief_mod
from sessionorc import cadence
from shiftlead import layers, repoconfig


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def _layer_repo(root: Path, files: dict[str, str]) -> str:
    root.mkdir(parents=True)
    _git(root, "init", "-q")
    for rel, text in files.items():
        p = root / "shiftlead" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "layer")
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def two_layers(tmp_path):
    """A followed layer pinned at its first commit (its working tree moved on since), then one's own."""
    followed = tmp_path / "theirs"
    pin = _layer_repo(
        followed,
        {"briefs/grinder.md": "theirs: test twice\n", "entry.md": "theirs entry\n", "preferences.md": "- theirs\n"},
    )
    (followed / "shiftlead" / "briefs" / "grinder.md").write_text("theirs: an edit nobody pinned\n")
    own = tmp_path / "mine"
    _layer_repo(own, {"briefs/grinder.md": "mine: never on Fridays\n", "preferences.md": "- mine\n"})
    return [
        layers.Layer(root=followed, kind="followed", ref=pin, commit=pin[:7]),
        layers.Layer(root=own, kind="own", ref=None, commit="abc1234"),
    ]


def _machine(tmp_path, monkeypatch, text: str | None) -> None:
    reg = tmp_path / "reg"
    reg.mkdir(exist_ok=True)
    monkeypatch.setenv("AGENT_CADENCE_REG_DIR", str(reg))
    if text is not None:
        (reg / "cadence.toml").write_text(text)
    layers._listed.clear()


def test_the_raised_oldest_is_dev_cadences_layer_listing():
    """`OLDEST` is dev-cadence TD-132's merge (#326), the commit that ships `cadence_layer.py --json`."""
    assert cadence.OLDEST == "611d911b1d88cc492ef849aa226d90f47a60a7bd"


def test_no_layer_named_lists_nothing_and_runs_nothing(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, None)

    def run(*a, **k):
        raise AssertionError("the listing ran with no layer named")

    assert layers.listing(tmp_path, tmp_path, run=run) == []
    _machine(tmp_path, monkeypatch, 'publish-names = ["x"]\n')
    assert layers.listing(tmp_path, tmp_path, run=run) == []


def test_the_listing_is_agent_cadences_json_in_its_order(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "cadence.toml").write_text('[agent-cadence]\nsource = "x"\nref = "abc"\n')
    asked = []
    rows = [
        {"root": "/l/theirs", "kind": "followed", "ref": "f00", "commit": "f00"},
        {"root": "/l/broken", "kind": "own", "ref": None, "commit": None, "error": "not a repo"},
        # a followed layer is read at its pin alone, never its working tree: no pin, or one not a string, is left out
        {"root": "/l/unpinned", "kind": "followed", "commit": "f01"},
        {"root": "/l/badpin", "kind": "followed", "ref": 7, "commit": "f02"},
        {"root": "/l/mine", "kind": "own", "ref": None, "commit": "abc"},
    ]

    def run(argv, **k):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps({"layers": rows}), "")

    got = layers.listing(tmp_path, None, run=run)
    assert [(str(x.root), x.kind, x.ref) for x in got] == [("/l/theirs", "followed", "f00"), ("/l/mine", "own", None)]
    assert asked[0][-3:] == ["run", "cadence_layer.py", "--json"] and str(tmp_path) in asked[0]
    assert layers.listing(tmp_path, None, run=run) == got and len(asked) == 1, "one listing answers a team start"


def test_a_failed_listing_is_an_error_never_no_layer(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "cadence.toml").write_text('[agent-cadence]\nsource = "x"\nref = "abc"\n')

    def run(argv, **k):
        return subprocess.CompletedProcess(argv, 2, "", "cadence_layer: the layer file is not TOML\n")

    with pytest.raises(layers.ListingError, match="exited 2: cadence_layer: the layer file is not TOML"):
        layers.listing(tmp_path, None, run=run)


def test_no_agent_cadence_to_list_under_is_named_and_reads_no_layer(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    with pytest.raises(layers.NoSource, match=layers.NO_SOURCE):
        layers.listing(tmp_path, None)
    with pytest.raises(layers.NoSource):
        layers.person("grinder", tmp_path, [tmp_path])


def test_no_agent_cadence_is_said_at_ao_new_and_the_start_goes_on(tmp_path, monkeypatch, capsys):
    """`ao new --role`: with no agent-cadence under the repo or among the home's, the start names it and goes on
    with no addition (§4.8)."""
    from shiftlead import cli

    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    monkeypatch.setattr(cli, "_org_notes", lambda: (__import__("shiftlead.org").org.Org(), []))
    role = repoconfig.resolve_role(repoconfig.load(tmp_path), "grinder")
    assert cli._person(role, repoconfig.load(tmp_path)) == []
    assert f"{layers.NO_SOURCE} — the person's own additions are not read" in capsys.readouterr().err


def test_a_grinder_brief_holds_both_layers_under_your_own_rules(two_layers, tmp_path):
    parts = layers.brief_parts("grinder", two_layers)
    assert [p["ref"] for p in parts] == [two_layers[0].ref, None]
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "rules.md").write_text("the repo's own rule\n")
    cfg = repoconfig.load(tmp_path / "repo")
    role = repoconfig.resolve_role(cfg, "grinder")
    text, prompt_from = role.compose(["TD-001"], supplement="rules.md", person=parts)
    # the followed layer at its pin, never its working tree; then one's own; both before the repo's
    assert "theirs: test twice" in text and "an edit nobody pinned" not in text
    order = [
        text.index("## Your own rules"),
        text.index("theirs: test twice"),
        text.index("mine: never on Fridays"),
        text.index("## This repo's rules"),
        text.index("the repo's own rule"),
    ]
    assert order == sorted(order)
    assert f"— from your layer {two_layers[0].root} @ {two_layers[0].ref[:7]} —" in text
    # a replay makes the same text and names both layer files among its sources
    again, sources = brief_mod.fill(prompt_from, merged=False)  # the template as on disk, not as merged
    assert again == text
    named = {s["path"]: s for s in sources}
    assert named[parts[0]["path"]]["ref"] == two_layers[0].ref and named[parts[1]["path"]]["layer"] == "own"


def test_no_layer_reads_the_packages_alone(tmp_path):
    cfg = repoconfig.load(tmp_path)
    text, prompt_from = repoconfig.resolve_role(cfg, "grinder").compose(["TD-001"], person=[])
    assert "## Your own rules" in text and "{person}" not in text
    assert prompt_from["slots"]["{person}"] == {"text": "none"}
    assert brief_mod.fill(prompt_from, merged=False)[0] == text


def test_an_edit_to_ones_own_layer_is_read_by_the_next_fill(two_layers, tmp_path):
    cfg = repoconfig.load(tmp_path)
    _text, prompt_from = repoconfig.resolve_role(cfg, "grinder").compose(
        ["TD-001"], person=layers.brief_parts("grinder", two_layers)
    )
    # the package's template from disk: inside this checkout it would be read as origin has it, not as composed
    prompt_from["base"] = str(shutil.copy(prompt_from["base"], tmp_path / "template.md"))
    assert "nor on Mondays" not in brief_mod.fill(prompt_from)[0]
    # the followed layer's working tree moved before the start: read at its pin, so no change
    mine = two_layers[1].root / "shiftlead" / "briefs" / "grinder.md"
    mine.write_text("mine: never on Fridays, nor on Mondays\n")  # unsaved to git: one's own is its working tree
    text, sources = brief_mod.fill(prompt_from)
    assert "nor on Mondays" in text and str(mine) in [s["path"] for s in sources]


def test_a_layer_without_the_roles_file_adds_nothing(two_layers):
    assert layers.brief_parts("hunter", two_layers) == []
    assert layers.read(two_layers[0], "entry.md")[0] == "theirs entry\n"
    assert layers.read(two_layers[1], "entry.md") is None


def test_a_team_start_lists_under_the_homes_checkout_and_stops_on_a_failed_listing(tmp_path, monkeypatch):
    """`teams._person`: the home's checkout of the team's repo, else the agent-cadence source among the org's
    checkouts here; a failed listing is the start's error, by name."""
    from shiftlead import org as orgmod
    from shiftlead import teams

    repo, source = tmp_path / "repo", tmp_path / "agent-cadence"
    repo.mkdir()
    (source / "files").mkdir(parents=True)
    (source / "sync.sh").write_text("")
    org = orgmod.Org(checkouts={"app": {"here": repo}, "agent-cadence": {"here": source}})
    asked = []

    def listing(where, src):
        asked.append((where, src))
        raise layers.ListingError("agent-cadence's layer listing exited 2")

    monkeypatch.setattr(layers, "listing", listing)
    with pytest.raises(teams.TeamError, match="team t: g: agent-cadence's layer listing exited 2"):
        teams._person(org, "app", repoconfig.resolve_role(repoconfig.load(repo), "grinder"), "here", "team t: g")
    assert asked == [(repo, source)]
    # neither holds agent-cadence: none, marked so the start names it once (`plan`'s notes)

    def none_here(where, src):
        raise layers.NoSource(layers.NO_SOURCE)

    monkeypatch.setattr(layers, "listing", none_here)
    grinder = repoconfig.resolve_role(repoconfig.load(repo), "grinder")
    assert teams._person(org, "app", grinder, "here", "team t: g") == ([], True)
    monkeypatch.setattr(layers, "listing", listing)
    # a role whose brief is the repo's own, whole, has no place for them: nothing is listed
    assert teams._person(org, "app", repoconfig.Role(name="own", root=repo), "here", "team t: o") == ([], False)
    assert len(asked) == 1


def test_a_followed_layer_is_read_at_its_pin_where_its_checkout_lacks_the_directory(two_layers, tmp_path):
    """The followed clone may stand at a commit without `shiftlead/briefs/`: the read goes by the layer's root."""
    followed = two_layers[0]
    import shutil

    shutil.rmtree(followed.root / "shiftlead")
    parts = layers.brief_parts("grinder", [followed])
    assert parts and parts[0]["root"] == str(followed.root)
    assert brief_mod.layered(parts)[0].endswith("theirs: test twice")


def test_a_failed_listing_is_asked_once_per_start(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    asked = []

    def run(argv, **k):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "no\n")

    for _ in range(2):
        with pytest.raises(layers.ListingError):
            layers.listing(None, tmp_path, run=run)
    assert len(asked) == 1


def test_entry_and_work_texts_append_each_layers_addition_after_the_packages(tmp_path, monkeypatch):
    """`entry.md` and `work.md` additions follow the package's text in the listing's order, each under the line
    naming its source (§4.8); a followed layer is read at its pin, and its `preferences.md` is never among them."""
    followed, own = tmp_path / "theirs", tmp_path / "mine"
    pin = _layer_repo(followed, {"entry.md": "theirs entry\n", "work.md": "theirs work\n", "preferences.md": "- t\n"})
    (followed / "shiftlead" / "entry.md").write_text("theirs: an edit nobody pinned\n")
    _layer_repo(own, {"entry.md": "mine entry {repo}\n", "work.md": "mine work\n"})
    found = [
        layers.Layer(root=followed, kind="followed", ref=pin, commit=pin[:7]),
        layers.Layer(root=own, kind="own", ref=None, commit="abc1234"),
    ]
    monkeypatch.setattr(layers, "listing", lambda where, src: list(found))
    entry = layers.addition("entry.md", tmp_path, [])
    work = layers.addition("work.md", tmp_path, [])
    assert "an edit nobody pinned" not in entry and "- t" not in entry + work
    package = repoconfig.entry_text("app", "debt", "medium", "docs/ledger")
    text = repoconfig.entry_text("app", "debt", "medium", "docs/ledger", added=entry)
    assert text.startswith(package + "\n\n")
    order = [
        text.index(found[0].head()),
        text.index("theirs entry"),
        text.index(found[1].head()),
        text.index("mine entry {repo}"),  # the person's slot word is theirs, never filled
    ]
    assert order == sorted(order)
    work_package = repoconfig.work_text("TD-9", "app", "docs/ledger", "card")
    got = repoconfig.work_text("TD-9", "app", "docs/ledger", "card", added=work)
    assert got == f"{work_package}\n\n{work}" and got.index("theirs work") < got.index("mine work")


def test_no_layer_adds_nothing_no_agent_cadence_is_named_and_a_failed_listing_is_an_error(tmp_path, monkeypatch):
    _machine(tmp_path, monkeypatch, None)
    assert layers.addition("entry.md", tmp_path, [tmp_path]) == ""
    assert repoconfig.entry_text("a", "b", "c", "d", added="") == repoconfig.entry_text("a", "b", "c", "d")
    _machine(tmp_path, monkeypatch, '[[layers]]\npath = "~/x.md"\n')
    # no agent-cadence to list them: the text names it in their place, and the start goes on
    assert (
        layers.addition("work.md", tmp_path, [tmp_path]) == f"— {layers.NO_SOURCE}: your own additions are not read —"
    )

    def listing(where, src):
        raise layers.ListingError("agent-cadence's layer listing exited 2")

    monkeypatch.setattr(layers, "listing", listing)
    with pytest.raises(layers.ListingError, match="exited 2"):
        layers.addition("work.md", tmp_path, [])


def test_the_directors_preferences_are_ones_own_layers_alone_listed_with_no_repo(two_layers, tmp_path, monkeypatch):
    """`preferences()`: the person's own layer's `preferences.md`, never a followed one's, listed with no repo
    under the agent-cadence source among the home's repos (§4.8, §4.9b)."""
    asked = []

    def listing(where, src):
        asked.append((where, src))
        return list(two_layers)

    monkeypatch.setattr(layers, "listing", listing)
    assert layers.preferences([]) == two_layers[1].root / "shiftlead" / "preferences.md"
    assert asked == [(None, None)]
    # one's own without the file: none, though the followed layer has one
    (two_layers[1].root / "shiftlead" / "preferences.md").unlink()
    assert layers.preferences([]) is None

    def none_here(where, src):
        raise layers.NoSource(layers.NO_SOURCE)

    monkeypatch.setattr(layers, "listing", none_here)
    with pytest.raises(layers.NoSource):
        layers.preferences([])


def test_the_last_own_layer_with_preferences_wins(two_layers, tmp_path, monkeypatch):
    """Two own layers both holding `preferences.md`: the later one in the listing's order is the director's."""
    later = tmp_path / "mine-later"
    _layer_repo(later, {"preferences.md": "- mine, later\n"})
    found = [*two_layers, layers.Layer(root=later, kind="own", ref=None, commit="def5678")]
    monkeypatch.setattr(layers, "listing", lambda where, src: list(found))
    assert layers.preferences([]) == later / "shiftlead" / "preferences.md"
    # the later own layer without one: the earlier own layer's
    (later / "shiftlead" / "preferences.md").unlink()
    assert layers.preferences([]) == two_layers[1].root / "shiftlead" / "preferences.md"


def test_a_reviewer_member_is_told_once_which_of_the_persons_and_the_repos_rules_wins(two_layers, tmp_path):
    """§4.9c *The person's own rules under a flow* (TD-2220): a member in the reviewer role gains the sentence with
    the template a review stage shares, once, before the person's part and the repo's."""
    (two_layers[1].root / "shiftlead" / "briefs" / "reviewer.md").write_text("mine: read the tests first\n")
    cfg = repoconfig.load(tmp_path)
    parts = layers.brief_parts("reviewer", two_layers)
    text, _ = repoconfig.resolve_role(cfg, "reviewer").compose(["TD-001"], person=parts)
    assert text.count(WHICH_WINS) == 1  # the whole paragraph (TD-2344)
    order = [
        text.index("## Your own rules"),
        text.index(WHICH_WINS),
        text.index("mine: read the tests first"),
        text.index("## This repo's rules"),
    ]
    assert order == sorted(order)


def test_told_keeps_each_part_by_source_beside_the_joined_text(tmp_path, monkeypatch):
    """`told` (§4.3 `start_parts`, TD-1017): the joined text is the package's then each layer's under its head,
    as `addition` joins them; the parts carry each source — a followed layer at its pin — and the package's is
    `alone` with no layer set. A layer set with no such file is no part, and the package's is not alone; with no
    agent-cadence to list them the parts are None and the text names the lack."""
    followed, own, bare = tmp_path / "theirs", tmp_path / "mine", tmp_path / "bare"
    pin = _layer_repo(followed, {"entry.md": "theirs entry\n"})
    _layer_repo(own, {"entry.md": "mine entry\n"})
    _layer_repo(bare, {"work.md": "only work\n"})
    found = [
        layers.Layer(root=followed, kind="followed", ref=pin, commit=pin[:7]),
        layers.Layer(root=own, kind="own", ref=None, commit="abc1234ffff"),
    ]
    monkeypatch.setattr(layers, "listing", lambda where, src: list(found))
    package = repoconfig.entry_text("app", "debt", "medium", "docs/ledger")
    text, parts = layers.told(package, "entry.md", tmp_path, [])
    assert text == repoconfig.entry_text(
        "app", "debt", "medium", "docs/ledger", added=layers.addition("entry.md", tmp_path, [])
    )
    assert parts == [
        {"source": "package", "text": package},
        {"source": "layer", "path": f"{followed}/shiftlead/entry.md", "commit": pin, "root": str(followed),
         "text": "theirs entry"},
        {"source": "layer", "path": f"{own}/shiftlead/entry.md", "commit": "abc1234ffff", "root": str(own),
         "text": "mine entry"},
    ]  # fmt: skip
    monkeypatch.setattr(
        layers, "listing", lambda where, src: [layers.Layer(root=bare, kind="own", ref=None, commit="1")]
    )
    assert layers.told(package, "entry.md", tmp_path, []) == (package, [{"source": "package", "text": package}])
    monkeypatch.setattr(layers, "listing", lambda where, src: [])
    assert layers.told(package, "entry.md", tmp_path, []) == (
        package,
        [{"source": "package", "text": package, "alone": True}],
    )

    def none_here(where, src):
        raise layers.NoSource(layers.NO_SOURCE)

    monkeypatch.setattr(layers, "listing", none_here)
    text, parts = layers.told(package, "entry.md", tmp_path, [])
    assert parts is None and text == f"{package}\n\n— {layers.NO_SOURCE}: your own additions are not read —"
