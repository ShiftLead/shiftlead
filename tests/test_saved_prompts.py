"""The person's saved prompts (design §4.5 *Saved prompts*, TD-3247, built by TD-3248): the reader of
`~/.shiftlead/prompts/`, the first two it writes where the folder is missing, **+ New**'s file, the pinned prompts on
Focus, **Saved ▾** on New session, the one insert they share, and `ao org check`'s warning for a role's retired
`prompts:` key."""

from __future__ import annotations

import errno
import os
import re
from pathlib import Path

import pytest
import yaml
from test_ui_send_key import PRELUDE, _probe

from shiftlead import org as orgmod
from shiftlead import orgcheck, repoconfig, saved_prompts

pytestmark = pytest.mark.unit


def write(folder: Path, name: str, text: str | bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(text if isinstance(text, bytes) else text.encode())
    return p


def rows(folder: Path) -> list[dict]:
    return saved_prompts.read(folder)["rows"]


# -- the reader ---------------------------------------------------------------------------------------------------


def test_the_order_is_the_names_by_code_point_and_a_title_comes_from_the_name(tmp_path):
    f = tmp_path / "prompts"
    for n in ("b.md", "B.md", "a.md", "20_review-pr.md", "10-.md"):
        write(f, n, "go\n")
    got = rows(f)
    assert [r["file"] for r in got] == ["10-.md", "20_review-pr.md", "B.md", "a.md", "b.md"]  # a capital first
    assert [r["title"] for r in got] == ["10-.md", "review pr", "B", "a", "b"]  # nothing left: the whole name


def test_a_file_is_its_frontmatter_and_its_body(tmp_path):
    f = tmp_path / "prompts"
    head = "---\ntitle: '  Close out '\npinned: true\ndescription: a tool's own key\n---\n"
    write(f, "a.md", head + "\n\nIs it done?\n\n")
    write(f, "b.md", "---\n---\nbody\n")  # an empty block is no keys
    write(f, "c.md", b"\xef\xbb\xbf---\r\ntitle: Win\r\n---\r\nline one\r\n\r\n<n> two\r\n")  # a BOM and CRLF
    write(f, "d.md", "no header\n---\nstill body\n")  # frontmatter only where the first line is ---
    a, b, c, d = rows(f)
    assert a == {
        "file": "a.md",
        "title": "Close out",
        "pinned": True,
        "body": "Is it done?",
        "first": "Is it done?",
        "opening": "Is it done?",
        "error": "",
    }
    assert (b["title"], b["pinned"], b["body"]) == ("b", False, "body")
    assert (c["title"], c["body"], c["first"]) == ("Win", "line one\n\n<n> two", "line one")
    assert d["body"] == "no header\n---\nstill body" and d["title"] == "d"
    long = "x" * 400
    write(f, "e.md", f"\n\n  \n{long}\n")
    assert rows(f)[-1]["opening"] == long[:300] and rows(f)[-1]["first"] == long


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("---\ntitle: x\nbody\n", "its header does not read"),  # no closing ---
        ("---\ntitle: [x\n---\nbody\n", "its header does not read"),  # YAML that does not parse
        ("---\n- a\n---\nbody\n", "its header does not read"),  # not a mapping
        ("---\ntitle: 3\n---\nbody\n", "its header does not read"),
        ('---\ntitle: "a\\nb"\n---\nbody\n', "its header does not read"),  # not one line
        ("---\npinned: 1\n---\nbody\n", "its header does not read"),
        ("---\ncreated: 2026-02-30\n---\nbody\n", "its header does not read"),  # ValueError, in an ignored key
        ("---\nn: !!int abc\n---\nbody\n", "its header does not read"),  # ValueError from a tag
        ("---\nx: " + "[" * 3000 + "\n---\nbody\n", "its header does not read"),  # RecursionError
        ('---\ntitle: "a \\ud800 b"\n---\nbody\n', "its header does not read"),  # a lone surrogate
        ("---\ntitle: x\n---\n\n  \n", "empty"),
        (saved_prompts.NEW_FILE, "empty"),  # what + New writes, until it is filled
        (b"\xff\xfe body", "not text"),
        (b"a" * (64 * 1024 + 1), "too large"),
    ],
)
def test_a_file_that_does_not_read_is_listed_with_why_never_pinned(tmp_path, text, error):
    write(tmp_path, "x.md", text if isinstance(text, bytes) else text.replace("title: x", "title: x\npinned: true"))
    (got,) = rows(tmp_path)
    assert (got["file"], got["error"], got["pinned"], got["body"]) == ("x.md", error, False, "")


def test_64_kib_is_read_and_a_byte_more_is_too_large(tmp_path):
    write(tmp_path, "x.md", b"a" * (64 * 1024))
    assert rows(tmp_path)[0]["error"] == ""


def test_only_regular_md_files_directly_in_it_are_read(tmp_path):
    f = tmp_path / "prompts"
    write(f, "ok.md", "go")
    write(f, ".hidden.md", "go")
    write(f, "notes.txt", "go")
    (f / "dir.md").mkdir()
    write(f / "sub", "deep.md", "go")
    os.mkfifo(f / "fifo.md")
    os.symlink(f / "ok.md", f / "link.md")  # a link followed to what it names
    os.symlink(tmp_path / "gone.md", f / "dangling.md")
    fd = os.open(os.fsencode(f) + b"/\xff.md", os.O_WRONLY | os.O_CREAT)  # a name that is not UTF-8
    os.close(fd)
    got = {r["file"]: r["error"] for r in rows(f)}
    assert got == {"dangling.md": "cannot be read", "link.md": "", "ok.md": ""}


def test_past_200_files_the_first_200_are_read_and_the_rest_counted(tmp_path):
    for i in range(205):
        write(tmp_path, f"{i:03d}.md", "go")
    got = saved_prompts.read(tmp_path)
    assert len(got["rows"]) == 200 and got["more"] == 5 and got["rows"][-1]["file"] == "199.md"


# -- the first two, + New -------------------------------------------------------------------------------------------


def test_a_missing_folder_is_made_with_the_first_two_once(tmp_path):
    f = tmp_path / "prompts"
    close, example = rows(f)
    assert (close["file"], close["title"], close["pinned"]) == ("10-close-out.md", "Close out", True)
    assert close["first"].startswith("Before closing out this session, run each of these checks.")
    assert [ln[:3] for ln in close["body"].split("\n") if ln[:1].isdigit()] == [f"{n}. " for n in range(1, 10)]
    assert "`Checked 1–9.`" in close["body"]  # the example names as many checks as the list has
    assert not re.search(r"<[^\s<>][^<>\n]*>", close["body"])  # no placeholder: the chip sends it as it stands
    head = yaml.safe_load((f / "10-close-out.md").read_text().split("\n---\n")[0].removeprefix("---\n"))
    assert (head["default"], head["version"]) == ("close-out", 2)  # which default it is, read by nothing yet
    assert (example["file"], example["title"], example["pinned"]) == ("20-example.md", "Example: a template", False)
    assert example["body"].startswith("Review PR #<n>: read the diff") and "note:" not in example["body"]
    assert "note: This is a saved prompt" in (f / "20-example.md").read_text()  # a key no reader reads
    (f / "10-close-out.md").unlink()
    (f / "20-example.md").unlink()
    assert rows(f) == []  # deleted, never given again: the folder's absence is the only test
    assert saved_prompts.pinned(f) == ([], 0)


def test_a_folder_that_exists_empty_gets_nothing_and_a_dangling_link_cannot_be_read(tmp_path):
    (tmp_path / "empty").mkdir()
    assert rows(tmp_path / "empty") == [] and not list((tmp_path / "empty").iterdir())
    link = tmp_path / "link"
    os.symlink(tmp_path / "gone", link)
    got = saved_prompts.read(link)
    assert (got["rows"], got["error"]) == ([], "cannot be read")
    assert not (tmp_path / "gone").exists()  # not seeded through the link
    with pytest.raises(OSError):
        saved_prompts.new_file(link)  # + New says why


def test_plus_new_writes_untitled_then_untitled_2_and_seeds_nothing(tmp_path):
    f = tmp_path / "prompts"
    assert saved_prompts.new_file(f).name == "untitled.md"
    assert sorted(p.name for p in f.iterdir()) == ["untitled.md"]  # a missing folder: the one file alone
    assert saved_prompts.new_file(f).name == "untitled-2.md"
    assert (f / "untitled-2.md").read_text() == "---\ntitle: Untitled\n---\n\n"
    assert {r["file"]: r["error"] for r in rows(f)} == {"untitled.md": "empty", "untitled-2.md": "empty"}


def test_pinned_is_the_pinned_rows_that_read_and_the_count_of_all(tmp_path):
    write(tmp_path, "a.md", "---\npinned: true\n---\none")
    write(tmp_path, "b.md", "---\npinned: false\n---\ntwo")
    write(tmp_path, "c.md", "---\npinned: true\n---\n")  # empty: never pinned
    got, n = saved_prompts.pinned(tmp_path)
    assert [r["file"] for r in got] == ["a.md"] and n == 3


def refuse(monkeypatch, name: str, err: OSError) -> None:
    """The module's `open` refuses the files of that name with `err`, and opens every other."""

    def opened(p, *a, **kw):
        if Path(p).name == name:
            raise err
        return open(p, *a, **kw)

    monkeypatch.setattr(saved_prompts, "open", opened, raising=False)


def test_a_folder_whose_path_cannot_be_looked_at_is_never_seeded(tmp_path, monkeypatch):
    f, real = tmp_path / "prompts", os.lstat

    def lstat(p, **kw):
        if os.fspath(p) == str(f):
            raise PermissionError(errno.EACCES, "denied", str(p))
        return real(p, **kw)

    monkeypatch.setattr(os, "lstat", lstat)
    assert saved_prompts.read(f) == {"folder": str(f), "rows": [], "more": 0, "error": ""}
    assert not f.exists()  # only a path known to be missing is made


def test_a_folder_that_cannot_be_made_lists_nothing_and_says_nothing(tmp_path):
    os.symlink(tmp_path / "gone", tmp_path / "home")  # the path is missing, and no folder can be made under it
    f = tmp_path / "home" / "prompts"
    assert saved_prompts.read(f) == {"folder": str(f), "rows": [], "more": 0, "error": ""}


def test_a_first_file_another_read_wrote_meanwhile_is_kept_and_the_other_still_written(tmp_path, monkeypatch):
    f, real = tmp_path / "prompts", os.makedirs

    def makedirs(p, **kw):
        real(p, **kw)
        write(f, "10-close-out.md", "theirs")

    monkeypatch.setattr(os, "makedirs", makedirs)
    assert [(r["file"], r["title"]) for r in rows(f)] == [
        ("10-close-out.md", "close out"),
        ("20-example.md", "Example: a template"),
    ]
    assert (f / "10-close-out.md").read_text() == "theirs"


def test_a_first_file_that_cannot_be_written_ends_the_seeding(tmp_path, monkeypatch):
    f = tmp_path / "prompts"
    refuse(monkeypatch, "10-close-out.md", OSError(errno.ENOSPC, "no space left"))
    assert saved_prompts.read(f) == {"folder": str(f), "rows": [], "more": 0, "error": ""}
    assert f.is_dir() and not list(f.iterdir())  # the second is not tried


def test_a_file_that_cannot_be_opened_is_listed_as_such_beside_the_others(tmp_path, monkeypatch):
    write(tmp_path, "a.md", "---\npinned: true\n---\ngo")
    write(tmp_path, "b.md", "go")
    refuse(monkeypatch, "a.md", PermissionError(errno.EACCES, "denied"))
    a, b = rows(tmp_path)
    assert (a["file"], a["error"], a["pinned"], a["body"]) == ("a.md", "cannot be read", False, "")
    assert (b["file"], b["error"], b["body"]) == ("b.md", "", "go")


def test_plus_new_gives_up_once_ten_thousand_untitled_names_are_taken(tmp_path, monkeypatch):
    tried = []

    def taken(p, *a, **kw):
        tried.append(Path(p).name)
        assert len(tried) <= 10000, "the search for a free name does not end"
        raise FileExistsError(errno.EEXIST, "File exists", str(p))

    monkeypatch.setattr(saved_prompts, "open", taken, raising=False)
    with pytest.raises(FileExistsError):
        saved_prompts.new_file(tmp_path)
    assert (tried[0], tried[1], tried[-1], len(tried)) == ("untitled.md", "untitled-2.md", "untitled-10000.md", 10000)


# -- the pages ------------------------------------------------------------------------------------------------------


def pins(n: int) -> list[dict]:
    return [
        {
            "file": f"{i}.md",
            "title": f"Prompt number {i} with a long title",
            "pinned": True,
            "body": f"say <{i}>",
            "first": f"say <{i}>",
            "opening": f"say <{i}>",
            "error": "",
        }
        for i in range(n)
    ]


def focus(monkeypatch, tmp_path, rec: dict, pinned: list[dict]) -> str:
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as uiapp

    base = {
        "id": "ao-p",
        "name": "mine",
        "kind": "agent",
        "adapter": "claude-code",
        "dir": str(tmp_path),
        "state": "idle",
        "unattended": False,
        "pane": True,
        "tail": [],
        "since": "2026-12-15T16:00:00Z",
        "created": "2026-12-15T15:00:00Z",
        "confidence": "hook",
    }
    v = uiapp.view({**base, **rec})
    return uiapp.templates.get_template("focus.html").render(
        s={**v, "grants_all": [], "ready": []},
        host="h",
        active="Sessions",
        pinned=pinned,
        saved_count=len(pinned),
        composer="folded",
    )


def test_focus_draws_the_pinned_prompts_beside_send_and_four_on_the_bar(monkeypatch, tmp_path):
    html = focus(monkeypatch, tmp_path, {}, pins(6))
    chips = html[html.index('id="promptchips"') : html.index('id="send"')]
    assert chips.count("pinchip") == 6 and chips.index('data-file="0.md"') < chips.index('data-file="5.md"')
    assert 'data-text="say &lt;0&gt;"' in chips and ">Prompt number 0 with a …<" in chips  # cut at 24, with …
    assert 'title="Prompt number 0 with a long title&#10;say &lt;0&gt;"' in chips
    bar = html[html.index('id="pinbar"') : html.index('id="cbattach"')]
    assert bar.count('class="btn sm chip pinchip"') == 4 and ">+2 ▾<" in bar
    menu = bar[bar.index('class="menu"') :]  # every pinned prompt, those the bar draws hidden until it cannot
    assert menu.count(" pinchip") == 6 and menu.count('<button type="button" hidden') == 4
    assert "hidden" not in html[html.index('id="pinbar"') - 40 : html.index('id="pinbar"')]
    four = focus(monkeypatch, tmp_path, {}, pins(4))
    assert 'id="pinmore" hidden>' in four and four.count("pinchip") == 12


def test_an_unattended_record_carries_them_hidden_and_a_shell_none(monkeypatch, tmp_path):
    html = focus(monkeypatch, tmp_path, {"unattended": True}, pins(1))
    assert 'promptchips hidden" id="promptchips"' in html and 'pinbar hidden" id="pinbar"' in html  # a Take over shows
    assert "pinchip" not in focus(monkeypatch, tmp_path, {"kind": "shell", "agent": False}, pins(1))
    assert "pinchip" not in focus(monkeypatch, tmp_path, {}, [])


def test_both_places_are_marked_empty_only_with_nothing_pinned(monkeypatch, tmp_path):
    """TD-3304: `nopins` is what `app.css` hides the chips' place and the bar's by."""
    for pinned in ([], pins(1)):
        html = focus(monkeypatch, tmp_path, {}, pinned)
        for place in ("promptchips", "pinbar"):
            tag = re.search(rf'<span class="([^"]*)" id="{place}"', html)
            assert tag and ("nopins" in tag[1].split()) is (not pinned), (place, len(pinned))


def test_the_routes_read_the_folder_and_plus_new_writes(subprocess_agent, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from shiftlead.ui.app import create_app

    f = tmp_path / "prompts"
    monkeypatch.setattr(saved_prompts, "folder", lambda: f)
    with TestClient(create_app()) as c:
        got = c.get("/api/saved_prompts").json()
        assert [r["file"] for r in got["rows"]] == ["10-close-out.md", "20-example.md"]  # the first two
        assert got["folder"] == str(f) and got["more"] == 0 and "folder_link" in got
        assert all("file_link" in r for r in got["rows"])
        assert isinstance(got["file_form"], bool)  # the Saved tab's ✎, + New and Open folder, else the path (TD-3249)
        made = c.post("/api/saved_prompts/new").json()
        assert made["file"] == "untitled.md" and "file_link" in made
        assert 'id="newsaved"' in c.get("/new").text  # the count is above none
        for p in f.iterdir():
            p.unlink()
        assert 'id="newsaved"' not in c.get("/new").text
        assert "prompts" not in c.get("/api/roles").json()["roles"][0]
    monkeypatch.setattr(saved_prompts, "folder", lambda: tmp_path / "gone-link")
    os.symlink(tmp_path / "nowhere", tmp_path / "gone-link")
    with TestClient(create_app()) as c:
        assert "error" in c.post("/api/saved_prompts/new").json()


@pytest.mark.parametrize(
    ("person", "form"),
    [
        ({}, True),  # the default editor names a file
        ({"open_in": "none"}, False),
        ({"open_in": {"label": "Zed", "url": "zed://open"}}, False),  # a template without {path}
    ],
)
def test_the_route_says_whether_the_editor_has_a_file_form(subprocess_agent, tmp_path, monkeypatch, person, form):
    """TD-3302: what the Saved tab draws ✎, + New and Open folder by (§4.5 *The page edits no prompt*)."""
    from fastapi.testclient import TestClient

    from shiftlead.ui import uiconf
    from shiftlead.ui.app import create_app

    monkeypatch.setattr(saved_prompts, "folder", lambda: tmp_path / "prompts")
    with TestClient(create_app()) as c:
        # the person's settings as this test has them, whatever the page's own reads of the child's answer
        monkeypatch.setattr(uiconf, "_read", {**uiconf._read, "person": person})
        monkeypatch.setattr(uiconf, "set_read", lambda answer: None)
        got = c.get("/api/saved_prompts").json()
    assert got["file_form"] is form
    assert got["rows"] and all((r["file_link"] is not None) is form for r in got["rows"])


# -- the one insert -------------------------------------------------------------------------------------------------

INSERT = (
    PRELUDE
    + """
const box = (value, a, b) => ({ value, selectionStart: a, selectionEnd: b, disabled: false, events: 0,
  focus: noop, dispatchEvent() { this.events++; } });
const run = (b, body) => { let unfolded = 0; const ok = AO.insertSaved(b, body, () => unfolded++);
  return { ok, value: b.value, sel: [b.selectionStart, b.selectionEnd], unfolded, events: b.events }; };
const out = {
  placeholder: run(box("ab", 1, 1), "Review PR #<n>: go"),
  none: run(box("ab", 1, 1), "plain"),
  over: run(box("a SEL b", 2, 5), "<what happened> then <n>"),
  br: run(box("", 0, 0), "x<br>y"),
  not: run(box("", 0, 0), "a < b > c <\\nd> e"),
  off: run(Object.assign(box("kept", 4, 4), { disabled: true }), "<x>"),
};
console.log(JSON.stringify(out));
"""
)


def test_a_saved_prompt_goes_in_at_the_caret_its_first_placeholder_selected():
    """§4.5 *A press on a row*: over a selection, the draft around it kept, the first `<[^\\s<>][^<>\\n]*>` selected
    with its brackets, else the caret at the end of what went in; a folded composer unfolds first; nothing while the
    box is disabled."""
    got = _probe(INSERT)
    want = {"ok": True, "value": "aReview PR #<n>: gob", "sel": [12, 15], "unfolded": 1, "events": 1}
    assert got["placeholder"] == want
    assert got["none"]["value"] == "aplainb" and got["none"]["sel"] == [6, 6]
    assert got["over"]["value"] == "a <what happened> then <n> b" and got["over"]["sel"] == [2, 17]
    assert got["br"]["sel"] == [1, 5]  # the person writes the file: a <br> is a placeholder too
    assert got["not"]["sel"] == [16, 16]  # `< b >` starts with white space, `<\\nd>` crosses a line
    assert got["off"] == {"ok": False, "value": "kept", "sel": [4, 4], "unfolded": 0, "events": 0}


# -- ao org check ---------------------------------------------------------------------------------------------------


def test_org_check_names_each_role_block_that_still_sets_prompts(tmp_path, monkeypatch):
    """§4.8 *A role carries no prompts*: a warning per block — `org.yml`'s `roles:`, a checkout's `.shiftlead.yml`
    roles and a role directory — and never a lack."""
    home = tmp_path / "home"
    monkeypatch.setenv("SHIFTLEAD_HOME", str(home))
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / ".shiftlead.yml").write_text("roles: {plain: {prompts: [{label: a, text: b}]}, grinder: {lane: [x]}}\n")
    d = home / "roles" / "scout"
    d.mkdir(parents=True)
    (d / "role.yml").write_text("prompts: [{label: a, text: b}]\n")
    (d / "template.md").write_text("scout\n")
    org = orgmod.Org(path=home / "org.yml")
    org.roles = {"plain": repoconfig._role_block("plain", {"prompts": None}, "org.yml: roles"), "grinder": {}}
    tail = "`prompts:` is read by nothing: saved prompts are files in ~/.shiftlead/prompts/"
    want = [
        f"{home / 'org.yml'}: role plain: {tail}",
        f"{repo / '.shiftlead.yml'}: role plain: {tail}",
        f"{d / 'role.yml'}: role scout: {tail}",
    ]
    assert orgcheck.role_prompts(org, [repo], repoconfig.visible([repo])) == want
    got = orgcheck.check(org, [], "h", [str(repo)], [])
    assert all(w in got["warnings"] for w in want)
    assert not any("prompts" in line for line in got["lacks"])
