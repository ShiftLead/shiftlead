"""TD-219 slices 3 and 4, design §4.9 *Add an entry to the ledger* and §4.5a **Add entry…** / **Open a
session**: one form from the Repo page and the team card, and the session way out of it — an
interactive session in a new worktree `entry-<n>`, with the role the team's `entries:` names for the
Type, at the prompt; its composer text comes back to the page and nothing is typed into the pane."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

# the close of the Open a session line (§4.5a, TD-1190)
COMPOSER = "with your words in its composer, not sent."


def world(tmp_path, *, team: bool = True, entries: dict | None = None, seat: bool = True):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "samscrape"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    roster = tmp_path / "repos.txt"
    roster.write_text(f"{repo}\n")
    (home / "hosts.yml").write_text(f"local:\n  name: kmaster\n  local: true\n  repos_registry: {roster}\n")
    doc: dict = {"projects": {"sam": {"repos": {"samscrape": {"kmaster": str(repo)}}}}, "roles": {"designer": {}}}
    if team:
        t = {"repo": "samscrape", "manager": {"name": "manager-sam"}}
        if seat:
            t["techlead"] = {"name": "techlead-sam"}
        t["members"] = [{"role": "grinder"}]
        if entries:
            t["entries"] = entries
        doc["teams"] = {"sam-grind": t}
    (home / "org.yml").write_text(yaml.safe_dump(doc))
    return repo


def fake(fleet, taken=(), created=None, handed=None, checks=None):
    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            if method == "name_check":
                if checks and kw["name"] in checks:
                    return checks[kw["name"]]
                return {"verdict": "live" if kw["name"] in taken else "free"}
            if method == "entry_add":
                handed.append(kw)
                seat = kw["teams"][0]["seat"]
                return {"id": "m-1", "to": seat, "team": kw["teams"][0]["team"], "read_when": "fills this seat"}
            if method == "create":
                created.append(kw)
                return {"id": f"ao-samscrape-{kw['name']}", "name": kw["name"], "state": "starting"}
            return {"list": fleet, "repos": {}, "doing_log": {}, "usage": {}, "host": {"name": "kmaster"}}.get(
                method, {}
            )

    return Fake


def client(monkeypatch, tmp_path, Fake):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui

    monkeypatch.setattr(ui, "LocalClient", Fake)
    return TestClient(ui.create_app())


def test_open_a_session_starts_the_types_role_interactive_in_a_new_worktree_with_no_prompt(tmp_path, monkeypatch):
    repo = world(tmp_path, entries={"feature": "designer"})
    created: list[dict] = []
    manager = {"id": "ao-samscrape-manager-sam", "name": "manager-sam", "state": "idle", "team": "sam-grind"}
    c = client(monkeypatch, tmp_path, fake([manager], taken={"entry-1"}, created=created))
    # the line under the button, as the Type changes: the first free number, the role entries: names
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "feature"}).json()
    assert (got["team"], got["role"], got["name"]) == ("sam-grind", "designer", "entry-2")
    assert got["line"] == f"Starts an interactive designer session in a new worktree, {COMPOSER}"
    assert c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()["role"] == "techlead"
    # the press: interactive, in worktree entry-2, the role, the team's badge, its live manager, no prompt
    words = "The Inbox lists a board item only once it is due."
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "feature", "words": words})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert "intake_part" not in kw  # the form's own start names no part
    # **Start session** on a part of *Entries to review* (§4.9f, TD-3639): the create names it
    created.clear()
    part = {"repo": "samscrape", "type": "debt", "words": words, "intake_part": "n-0a1b2c3d.1"}
    assert c.post("/api/entry/session", json=part).status_code == 200
    assert created[0]["intake_part"] == "n-0a1b2c3d.1"
    created[:] = [kw]
    assert (kw["name"], kw["worktree"], kw["dir"], kw["repo"]) == (
        "entry-2",
        "entry-2",
        str(repo.resolve()),
        str(repo.resolve()),
    )
    assert kw["unattended"] is False and kw["prompt"] == "" and kw["role"] == "designer" and kw["team"] == "sam-grind"
    assert kw["project"] == "sam"  # the repo's project, as New session's badge (§4.9, TD-1043)
    assert kw["controllers"] == ["ao-samscrape-manager-sam"]
    assert kw["context_bound"] is None  # a person's own session takes no default bound (§4.8, TD-249)
    # entry.md's lines, filled with the Add entry reader's constants, are the session's start context (§4.3, TD-283
    # part 2, TD-1664): the create carries them, and none of this start's values
    from shiftlead import repoconfig

    assert kw["start_context"] == repoconfig.entry_text(
        *(repoconfig.ADDED_ENTRY[s] for s in repoconfig.ENTRY_SLOTS), moved=False
    )
    assert "its repo is the repo in your first message's values" in kw["start_context"]
    assert "samscrape" not in kw["start_context"] and words not in kw["start_context"]
    # …and the composer holds the values block, then the person's words
    values = "Add entry values — repo: samscrape, Type: feature, Priority: medium, ledger: docs/technical_debt.md"
    assert r.json()["text"] == f"{values}\n\n{words}" and r.json()["id"] == "ao-samscrape-entry-2"


def test_a_repo_no_team_services_starts_plain_with_no_badge(tmp_path, monkeypatch):
    world(tmp_path, team=False)
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()
    assert got["role"] == "plain" and got["team"] == ""
    assert got["line"] == f"Starts an interactive plain session in a new worktree, {COMPOSER}"  # no tail (TD-1190)
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "words": ""})
    (kw,) = created
    assert kw["role"] == "plain" and kw["team"] == "" and kw["controllers"] == [] and kw["unattended"] is False
    assert kw["project"] == "sam"  # the badge is the repo's, team or none (TD-1043)
    # with **What** empty the composer is empty, and the session is told the same
    from shiftlead import repoconfig

    assert (
        r.json()["text"]
        == "Add entry values — repo: samscrape, Type: debt, Priority: medium, ledger: docs/technical_debt.md"
    )
    assert kw["start_context"] == repoconfig.entry_text(
        *(repoconfig.ADDED_ENTRY[s] for s in repoconfig.ENTRY_SLOTS), moved=False
    )


def test_two_open_a_session_starts_of_different_teams_on_one_project_may_mail_each_other(tmp_path, monkeypatch):
    """TD-1043, design §4.10 *across teams, by project*: a session from **Open a session** carries its repo's
    `project` badge beside its team's, so two of them, of two teams whose repos one project lists, have the
    project edge, which an empty badge on either side never gave."""
    from sessionorc import mail, models

    world(tmp_path)
    other = tmp_path / "samweb"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    home = tmp_path / "home"
    (tmp_path / "repos.txt").write_text(f"{tmp_path / 'samscrape'}\n{other}\n")
    doc = yaml.safe_load((home / "org.yml").read_text())
    doc["projects"]["sam"]["repos"]["samweb"] = {"kmaster": str(other)}
    doc["teams"]["web-grind"] = {"repo": "samweb", "manager": {"name": "manager-web"}, "members": [{"role": "grinder"}]}
    (home / "org.yml").write_text(yaml.safe_dump(doc))
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    for repo in ("samscrape", "samweb"):
        r = c.post("/api/entry/session", json={"repo": repo, "type": "debt", "words": ""})
        assert r.status_code == 200, r.text
    assert [(kw["team"], kw["project"]) for kw in created] == [("sam-grind", "sam"), ("web-grind", "sam")]
    records = {
        f"ao-{i}": models.Session(
            id=f"ao-{i}",
            name=kw["name"],
            kind="claude",
            adapter="claude-code",
            dir=kw["dir"],
            team=kw["team"],
            project=kw["project"],
        )
        for i, kw in enumerate(created)
    }
    assert mail.message_edge(records, "ao-0", "ao-1", kind="note") == "project"
    assert mail.message_edge(records, "ao-1", "ao-0", kind="note") == "project"


def test_two_add_entry_starts_share_their_start_context_and_each_composer_holds_its_own_values(tmp_path, monkeypatch):
    """TD-1664, design §4.3 *The shared text goes in the system prompt, the per-start text after it*: two **Open a
    session** starts with different repos, Types and Priorities hand `create` the same `start_context`, so the second
    reads the first's system prompt from the cache; what differs between them, and the person's words, is in each
    one's composer text."""
    world(tmp_path)
    other = tmp_path / "samweb"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    home = tmp_path / "home"
    (tmp_path / "repos.txt").write_text(f"{tmp_path / 'samscrape'}\n{other}\n")
    doc = yaml.safe_load((home / "org.yml").read_text())
    doc["projects"]["sam"]["repos"]["samweb"] = {"kmaster": str(other)}
    (home / "org.yml").write_text(yaml.safe_dump(doc))
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    a = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "priority": "high", "words": "fix it"})
    b = c.post("/api/entry/session", json={"repo": "samweb", "type": "feature", "priority": "low", "words": ""})
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
    assert created[0]["start_context"] == created[1]["start_context"]
    assert a.json()["text"] == (
        "Add entry values — repo: samscrape, Type: debt, Priority: high, ledger: docs/technical_debt.md\n\nfix it"
    )
    assert b.json()["text"].startswith("Add entry values — repo: samweb, Type: feature, Priority: low, ledger: ")
    assert "\n" not in b.json()["text"]  # no words: the block alone


def test_entry_values_is_one_labelled_line():
    from shiftlead.ui.app import entry_values

    assert entry_values("r", "debt", "low", "docs/ledger") == (
        "Add entry values — repo: r, Type: debt, Priority: low, ledger: docs/ledger"
    )


def test_a_bad_type_or_an_unknown_repo_is_refused_and_nothing_starts(tmp_path, monkeypatch):
    world(tmp_path)
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    assert c.get("/api/entry/plan", params={"repo": "samscrape", "type": "bug"}).status_code == 400
    assert c.post("/api/entry/session", json={"repo": "nope", "type": "debt"}).status_code == 404
    assert created == []


def test_the_button_is_drawn_on_the_repo_page_and_the_form_in_every_page(tmp_path, monkeypatch):
    repo = world(tmp_path)
    root = str(repo)
    reading = {"name": "samscrape", "root": root, "ledger": {"path": "docs/technical_debt.md", "entries": []}}

    class Fake(fake([])):
        async def call(self, method, **kw):
            if method == "repos":
                return {root: reading}
            return await super().call(method, **kw)

    c = client(monkeypatch, tmp_path, Fake)
    html = c.get("/repo/samscrape").text
    assert 'data-addentry="samscrape"' in html and 'id="entrydlg"' in html
    assert 'id="entryhand"' in html and "Hand to the techlead" in html  # slice 4


def test_hand_to_the_techlead_sends_the_words_to_the_repos_first_seat_and_names_the_message(tmp_path, monkeypatch):
    """§4.5a Add entry form → **Hand to the techlead** (TD-219 slice 4): the plan says who takes it and
    when it is read — a seat nobody fills reads *fills this seat* — and the press hands `entry_add` the
    repo's checkout, the Type, the words and the servicing teams with their seats; the toast names
    the seat and the message and links its page."""
    repo = world(tmp_path)
    handed: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], handed=handed))
    hand = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()["hand"]
    assert (hand["team"], hand["name"], hand["why"]) == ("sam-grind", "techlead-sam", "")
    assert hand["to"].endswith("techlead-sam")
    assert hand["line"] == "No techlead is running: one starts on the next tick and reads it first."  # on call
    r = c.post("/api/entry/hand", json={"repo": "samscrape", "type": "feature", "words": "a board line is hidden"})
    assert r.status_code == 200, r.text
    (kw,) = handed
    assert (kw["repo"], kw["type"], kw["text"]) == (str(repo.resolve()), "feature", "a board line is hidden")
    assert kw["teams"] == [{"team": "sam-grind", "seat": hand["to"]}]
    got = r.json()
    assert got["text"] == "handed to techlead-sam · m-1" and got["href"] == "/inbox/m-1"


def test_a_live_seat_says_its_own_sentence(tmp_path, monkeypatch):
    """The sentence under the button is the seat's record's own when one is live (the agent's
    `refill`, an ask's sentence with no bound), not the one for a seat nobody fills."""
    world(tmp_path)
    from shiftlead import org as orgmod
    from shiftlead import teams

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    org = orgmod.load(tmp_path / "home" / "org.yml")
    t = org.teams["sam-grind"]
    sid = teams.seat_id(org, t, "kmaster", "kmaster")
    live = {"id": sid, "name": "techlead-sam", "state": "working", "read_when": {"refill": "read when its turn ends"}}
    c = client(monkeypatch, tmp_path, fake([live]))
    assert c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()["hand"]["line"] == (
        "Read when its turn ends."
    )


@pytest.mark.parametrize(("team", "seat", "why"), [(True, False, "this team has no techlead seat"),
                                                   (False, True, "no team services this repo")])  # fmt: skip
def test_hand_is_disabled_with_its_reason(tmp_path, monkeypatch, team, seat, why):
    """With no techlead seat, or no team at all, the plan carries the reason the button is disabled,
    in the design's words, and names no seat to hand to."""
    world(tmp_path, team=team, seat=seat)
    c = client(monkeypatch, tmp_path, fake([]))
    hand = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()["hand"]
    assert hand["why"] == why and hand["to"] == ""


def test_the_open_a_session_line_holds_no_name_typed_or_default_and_the_heading_names_the_ledger(tmp_path, monkeypatch):
    """§4.5a *Add entry form: Open a session* (TD-1190, built by TD-1197): the line under the button is one
    sentence that never names the session — the **Name** box beside it does — whether the name is the
    default or typed; and the plan carries the ledger the heading shows beside the repo."""
    world(tmp_path)
    c = client(monkeypatch, tmp_path, fake([]))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()
    typed = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt", "name": "inbox-counts"}).json()
    assert got["name"] == "entry-1" and typed["name"] == "inbox-counts"
    assert got["line"] == typed["line"] and "entry-1" not in got["line"] and "inbox-counts" not in typed["line"]
    assert got["ledger"] == "docs/technical_debt.md"
    from shiftlead.ui import app as ui

    js = (Path(ui.__file__).parent / "static" / "app.js").read_text()
    assert 'put("#entrywhere", `${v.repo} · ${v.ledger}`);' in js  # the heading's *<repo> · <ledger>*


def test_no_read_of_the_plan_blanks_a_line_or_disables_hand_while_it_waits():
    """TD-1197 (2): `plan()` writes each line from its answer only where the text changed, and sets no
    *…* reason before it asks, so a keystroke in **Name** leaves both buttons' lines standing; each line
    is drawn bare, with no *Hand to the techlead:* or *When it is read:* before it."""
    from shiftlead.ui import app as ui

    js = (Path(ui.__file__).parent / "static" / "app.js").read_text()
    body = js[js.index("    async function plan() {") : js.index("    hand.onclick = () => AO.timePress(")]
    assert 'textContent = ""' not in body and 'handWhy = "…"' not in body
    assert "if (el && el.textContent !== text) el.textContent = text;" in js
    assert 'put("#entryline", v.name_why || v.line || "");' in body
    assert 'put("#entrywhen", h.why || h.line || "");' in body
    assert "Hand to the techlead: ${" not in js and "`When it is read: ${h.line}`" not in js
    # a name not free: its reason in red and the box's border red, as the *taken* shot draws it
    assert '$("#entryline").classList.toggle("bad", !!v.name_why);' in body
    assert 'nameBox.classList.toggle("bad", !!v.name_why);' in body


def test_each_opening_of_the_add_entry_form_clears_a_taken_names_red():
    """TD-1244: `plan()` marks a name that is not free by a `bad` class on `#entryline` and the Name box
    (TD-1197); the form's open clears both, with the line's text, so a *taken* name's red line and border
    never carry into the next opening."""
    from shiftlead.ui import app as ui

    js = (Path(ui.__file__).parent / "static" / "app.js").read_text()
    start = js.index('    $("#entrywhere").textContent = repo;')
    opening = js[start : js.index("    nameBox.oninput = ", start)]
    assert 'nameBox.classList.remove("bad");' in opening
    assert '$("#entryline").classList.remove("bad");' in opening
    assert '$("#entryline").textContent = "";' in opening


def test_the_add_entry_dialog_alone_widens_to_720():
    """§4.5a *Add entry…* *Its layout*: the dialog's 720px is its own; `.maildlg`, which four other dialogs share,
    keeps 560px; and the Team pick keeps its `row` class, so `.maildlg .row[hidden]` still hides it."""
    from shiftlead.ui import app as ui

    root = Path(ui.__file__).parent
    css = (root / "static" / "app.css").read_text()
    assert "#entrydlg.maildlg { width: min(720px, 94vw); }" in css
    assert ".maildlg { width: min(560px, 92vw);" in css and ".maildlg .row[hidden] { display: none; }" in css
    html = (root / "templates" / "base.html").read_text()
    form = html[html.index('<dialog id="entrydlg"') : html.index("</dialog>", html.index('<dialog id="entrydlg"'))]
    assert 'title="what the session is told besides is on its Focus, in the Session card under told at start"' in form
    assert form.index('id="entryhand"') < form.index('id="entrygo"')  # Hand on the left, and first when stacked


@pytest.mark.parametrize(
    ("record", "line"),
    [
        (None, "No techlead is running: one starts on the next tick and reads it first."),
        ({"state": "exited"}, "No techlead is running: one starts on the next tick and reads it first."),
        ({"state": "closed", "read_when": {"refill": "x"}},
         "No techlead is running: one starts on the next tick and reads it first."),
        ({"state": "idle", "read_when": {"refill": "rings it now"}}, "Rings it now."),
        ({"state": "unreachable", "read_when": {"refill": "lands at the home; its host cannot be reached"}},
         "Lands at the home; its host cannot be reached."),
        ({"state": "working", "read_when": {"refill": "read when its turn ends."}}, "Read when its turn ends."),
    ],
)  # fmt: skip
def test_the_hand_line_is_in_the_forms_voice(record, line):
    """§4.5a *Add entry form: Hand to the techlead* (TD-1190): a seat on call — no record, or one exited or
    closed — reads *No techlead is running…*; any other record its own `refill` sentence (an unreachable seat's
    included), a capital first and one full stop at its end."""
    from shiftlead.ui.repo import entry_hand

    seat = {"team": "t", "seat": "ao-x-techlead", "name": "techlead-x", "techlead": "techlead-x"}
    records = {"ao-x-techlead": record} if record else {}
    assert entry_hand([seat], records)["line"] == line


def test_a_seat_with_no_checkout_is_not_read_as_no_seat():
    """From the review of slice 4: `teams.seat_id` answers "" both for a team with no techlead and
    for a seat whose home has no checkout on its host, and `entry_add` refuses both — but the reason
    under the button says which, so the person knows whether to add a seat or a checkout."""
    from shiftlead.ui.repo import entry_hand

    none = entry_hand([{"team": "t", "seat": "", "name": "", "techlead": ""}], {})
    assert none["why"] == "this team has no techlead seat" and none["to"] == ""
    bare = entry_hand([{"team": "t", "seat": "", "name": "", "techlead": "techlead-sam"}], {})
    assert bare["why"] == "techlead-sam: the techlead seat has no checkout on its host" and bare["to"] == ""


@pytest.mark.unit
def test_the_session_card_draws_told_at_start_folded_escaped_and_only_on_a_record_holding_one(tmp_path, monkeypatch):
    """§4.5a Focus side panel, Session card: **told at start** row (TD-283 part 2, TD-993): a row right after
    *started*, its value the start context's length in lines in a fold of its own, closed; the text the list's
    very next item, escaped with nothing in it a control — and no row, and no side-panel card, on a record
    without one or on a shell."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead.ui.app import templates, view

    base = {
        "id": "ao-x-entry-1", "name": "entry-1", "kind": "interactive", "adapter": "claude-code",
        "dir": str(tmp_path), "state": "idle", "since": "2026-10-04T07:00:00Z", "confidence": "hook",
        "pane": True, "tail": [], "created": "2026-10-04T07:00:00Z",
    }  # fmt: skip

    def page(**rec):
        v = view({**base, **rec})
        return templates.get_template("focus.html").render(
            s={**v, "grants_all": [], "ready": []}, host="h", active="Sessions", popped=False
        )

    told = "The person asked for a new entry.\n\n- **Read** <b>first</b>\n- [the site](https://example.com) `code`"
    html = page(start_context=told)
    assert 'id="toldcard"' not in html and 'data-side="told"' not in html  # the side-panel card is gone
    row = re.search(
        r'<dt>started</dt><dd>[^<]*</dd>\s*<dt>told at start</dt><dd><details class="toldfold"><summary>3 lines'
        r'</summary></details></dd>\s*<dd class="told"[^>]*>(.*?)</dd>',
        html,
        re.S,
    )
    assert row, "right after started, closed (no `open`), the text the dl's next child"  # blank lines not counted
    # the closed markdown subset (bold, code), every other character escaped, and no link: nothing pressable
    assert "<strong>Read</strong>" in row[1] and "<code>code</code>" in row[1]
    assert "&lt;b&gt;first&lt;/b&gt;" in row[1] and "<a " not in row[1] and "<button" not in row[1]
    assert "[the site](https://example.com)" in row[1]
    assert html.index("<dt>told at start</dt>") > html.index('data-side="session"')  # inside the Session card
    assert "told at start</dt>" not in page() and "told at start</dt>" not in page(start_context=None)
    assert "<summary>1 line</summary>" in page(start_context="one")
    assert "told at start</dt>" not in page(start_context=told, adapter="shell", agent=False)


@pytest.mark.unit
def test_told_at_start_heads_each_part_by_its_source_and_says_when_no_layer_was_set(tmp_path, monkeypatch):
    """§4.5a *told at start* (TD-1017): open, each part of the start context is headed by its source in the muted
    style — *package*, *layer ~/cadence-layer @ 3f2a1c9* — from the record's `start_parts`, never from the
    text's own lines; a one-part context whose package part says no layer was set ends with §4.8's no-layer line;
    a record holding only the joined text draws it as before."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    from shiftlead import layers
    from shiftlead.ui.app import templates, view

    base = {
        "id": "ao-x-entry-2", "name": "entry-2", "kind": "interactive", "adapter": "claude-code",
        "dir": str(tmp_path), "state": "idle", "since": "2026-12-03T07:00:00Z", "confidence": "hook",
        "pane": True, "tail": [], "created": "2026-12-03T07:00:00Z",
    }  # fmt: skip

    def told(**rec):
        v = view({**base, **rec})
        html = templates.get_template("focus.html").render(
            s={**v, "grants_all": [], "ready": []}, host="h", active="Sessions", popped=False
        )
        return re.search(r'<dd class="told"[^>]*>(.*?)</dd>', html, re.S)[1]

    head = "— from your layer ~/cadence-layer @ 3f2a1c9 —"
    joined = f"The package's **rules**.\n\n{head}\n\nmy own <b>rule</b>"
    two = [
        {"source": "package", "text": "The package's **rules**."},
        {"source": "layer", "text": "my own <b>rule</b>", "path": "/home/p/cadence-layer/shiftlead/entry.md",
         "commit": "3f2a1c9d0e", "root": "~/cadence-layer"},
    ]  # fmt: skip
    got = told(start_context=joined, start_parts=two)
    heads = re.findall(r'<div class="toldhead">(.*?)</div>', got)
    assert heads == ["package", "layer ~/cadence-layer @ 3f2a1c9"]
    assert got.index("package</div>") < got.index("<strong>rules</strong>") < got.index("@ 3f2a1c9</div>")
    assert got.index("@ 3f2a1c9</div>") < got.index("my own &lt;b&gt;rule&lt;/b&gt;")  # escaped, as before
    assert head not in got and "toldalone" not in got  # the session's own head line is not drawn: the part's is
    # one part, no layer set: the package's head, its text, and the no-layer line last
    one = told(
        start_context="The package's lines.",
        start_parts=[{"source": "package", "text": "The package's lines.", "alone": True}],
    )
    assert re.findall(r'<div class="toldhead">(.*?)</div>', one) == ["package"]
    alone = re.search(r'<div class="toldhead toldalone">(.*?)</div>', one, re.S)[1]
    assert alone.startswith("no agent-cadence layer: the package&#x27;s texts alone — name one in <code>")
    assert one.index("The package") < one.index("toldalone") and "<a " not in alone
    assert layers.NO_LAYER.startswith("no agent-cadence layer: the package's texts alone")
    # a record from before holds the joined text alone: drawn whole, with no head
    old = told(start_context=joined)
    assert "toldhead" not in old and "my own &lt;b&gt;rule&lt;/b&gt;" in old and head in old
    # parts this build cannot read draw as before too
    assert "toldhead" not in told(start_context=joined, start_parts=[{"source": "elsewhere", "text": "x"}])


def test_under_a_flow_a_feature_opens_its_design_stage(tmp_path, monkeypatch):
    """The first shape's item 4 (§4.9c *What this replaces*; TD-309 slice 3b): with no `entries:` written, a team
    running `td` opens a feature with the design stage's role — the line under the button says designer — and a debt
    with the techlead."""
    world(tmp_path)
    doc = yaml.safe_load((tmp_path / "home" / "org.yml").read_text())
    doc["teams"]["sam-grind"]["flows"] = ["td"]
    (tmp_path / "home" / "org.yml").write_text(yaml.safe_dump(doc))
    c = client(monkeypatch, tmp_path, fake([]))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "feature"}).json()
    assert got["role"] == "designer" and "an interactive designer session" in got["line"]
    assert c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()["role"] == "techlead"


def test_each_way_out_hands_on_the_forms_draft_and_none_without_one(tmp_path, monkeypatch):
    """§4.5a *Add entry form: Attach / drop / paste* (TD-630, built by TD-633): where the form attached
    files, **Open a session** hands `draft` to the create and **Hand to the techlead** to `entry_add`,
    each of which claims the folder at the press (§4.4 *The Add entry form's draft*); a form that
    attached nothing hands none, and a draft that is not a string is refused before either is asked."""
    world(tmp_path)
    created: list[dict] = []
    handed: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created, handed=handed))
    body = {"repo": "samscrape", "type": "debt", "words": "see /h/attachments/draft-0a1b2c3d/shot.png"}
    assert c.post("/api/entry/session", json={**body, "draft": "draft-0a1b2c3d"}).status_code == 200
    assert c.post("/api/entry/hand", json={**body, "draft": "draft-0a1b2c3d"}).status_code == 200
    assert created[0]["draft"] == "draft-0a1b2c3d" and handed[0]["draft"] == "draft-0a1b2c3d"
    assert c.post("/api/entry/session", json={**body, "draft": ""}).status_code == 200
    assert c.post("/api/entry/hand", json=body).status_code == 200
    assert "draft" not in created[1] and "draft" not in handed[1]
    r = c.post("/api/entry/hand", json={**body, "draft": 7})
    assert r.status_code == 400 and "draft is the token" in r.json()["detail"] and len(handed) == 2


def test_attach_is_refused_in_place_where_the_team_runs_on_a_node(tmp_path, monkeypatch):
    """§4.5a *Add entry form: Attach / drop / paste* (TD-630): the plan says why **Attach** refuses —
    a repo whose servicing team runs on a node, in the words a node session's composer gets — and
    nothing where the team runs here; the form draws Attach, its picker, its ✕ and the hint under **What**."""
    world(tmp_path)
    c = client(monkeypatch, tmp_path, fake([]))
    assert c.get("/api/entry/plan", params={"repo": "samscrape"}).json()["attach"] == ""
    org = tmp_path / "home" / "org.yml"
    doc = yaml.safe_load(org.read_text())
    doc["teams"]["sam-grind"]["host"] = "node1"
    org.write_text(yaml.safe_dump(doc))
    got = c.get("/api/entry/plan", params={"repo": "samscrape"}).json()
    assert got["attach"] == "sam-grind runs on node1: this call does not cross the link"
    from shiftlead.ui import app as ui

    html = (Path(ui.__file__).parent / "templates" / "base.html").read_text()
    form = html[html.index('<dialog id="entrydlg"') : html.index("</dialog>", html.index('<dialog id="entrydlg"'))]
    what = form.index('id="entrywhat"')
    assert what < form.index('id="entryattach"') < form.index('name="entrytype"')
    assert '<input type="file" id="entryattachfile" multiple hidden>' in form
    assert 'id="entryattachcancel"' in form and "drop a file on the box" in form


def test_the_forms_what_is_tall_and_a_hidden_warning_draws_nothing():
    """TD-668: **What** is the tall textarea (the mockup's 132 px, not `.input`'s 34), and a `.warn`
    carrying `hidden` is hidden — `.warn` sets `display`, which beats the UA's `[hidden]`, so the
    form's error note drew as an empty orange box."""
    from shiftlead.ui import app as ui

    root = Path(ui.__file__).parent
    html = (root / "templates" / "base.html").read_text()
    assert '<textarea class="input tall" id="entrywhat" rows="6">' in html
    assert '<p class="note warn" id="entryerr" hidden></p>' in html
    css = (root / "static" / "app.css").read_text()
    assert ".warn[hidden] { display: none; }" in css
    assert "#entrywhat.tall { height: 132px; }" in css


# -- the **Name** box (§4.5a *Add entry form: Name*, TD-675 designed, TD-677 built) -------------------------


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]  # CI has no git identity
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def test_a_free_typed_name_starts_the_session_its_worktree_and_its_branch_under_it(tmp_path, monkeypatch):
    world(tmp_path)
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    # the box's prefill: the default, which the plan answers beside the name the press would take
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()
    assert (got["name"], got["default"], got["name_why"]) == ("entry-1", "entry-1", "")
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt", "name": "inbox-counts"}).json()
    assert (got["name"], got["default"], got["name_why"]) == ("inbox-counts", "entry-1", "")
    assert got["line"] == f"Starts an interactive techlead session in a new worktree, {COMPOSER}"
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "words": "", "name": "inbox-counts"})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert (kw["name"], kw["worktree"]) == ("inbox-counts", "inbox-counts")


def test_an_emptied_box_takes_the_default(tmp_path, monkeypatch):
    world(tmp_path)
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt", "name": ""}).json()
    assert (got["name"], got["name_why"]) == ("entry-1", "")
    assert c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "name": ""}).status_code == 200
    assert created[0]["name"] == "entry-1"


SLUG_WHY = "lowercase letters and digits, with single - between them: the name is the session's, its worktree's"
SLUG_WHY += " and its branch's"  # §4.5a's words, written out rather than imported


@pytest.mark.parametrize(
    "name, why",
    [
        ("Entry-2", SLUG_WHY),
        ("my entry", SLUG_WHY),
        ("entry-", SLUG_WHY),
        ("a--b", SLUG_WHY),
        ("x" * 33, SLUG_WHY),
        ("held", "held is running — switch to it, or pick another name"),
        ("gone", "gone names an exited session — pick another name"),
        ("alarm", "alarm was suspended by a person"),
        ("tree", "a worktree named tree exists — pick another name"),
        ("twig", "a branch named twig exists — the session would start on it; pick another name"),
    ],
)
def test_a_name_that_is_not_free_is_refused_in_the_boxs_words_at_the_check_and_at_the_press(
    tmp_path, monkeypatch, name, why
):
    repo = world(tmp_path)
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "branch", "twig")
    (repo / ".claude" / "worktrees" / "tree").mkdir(parents=True)
    checks = {
        "held": {"verdict": "live", "message": "held is running — switch to it, or pick another name"},
        "gone": {"verdict": "supersede", "message": "replaces the exited gone — run log kept"},
        "alarm": {"verdict": "suspended", "message": "alarm was suspended by a person at … — no session may take it"},
    }
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], created=created, checks=checks))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt", "name": name}).json()
    assert got["name_why"].startswith(why) and got["default"] == "entry-1"
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "name": name})
    assert r.status_code == 409 and r.json()["detail"].startswith(why)
    assert created == []  # refused, never replaced by another name


def test_the_defaults_loop_skips_a_number_whose_branch_or_worktree_or_holder_is_there(tmp_path, monkeypatch):
    repo = world(tmp_path)
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "branch", "entry-1")  # a leftover local branch: ensure_worktree would check it out
    (repo / ".claude" / "worktrees" / "entry-2").mkdir(parents=True)
    checks = {"entry-3": {"verdict": "supersede", "message": "replaces the exited entry-3 — run log kept"}}
    c = client(monkeypatch, tmp_path, fake([], checks=checks))
    got = c.get("/api/entry/plan", params={"repo": "samscrape", "type": "debt"}).json()
    assert (got["name"], got["default"]) == ("entry-4", "entry-4")


def test_the_form_draws_the_name_box_beside_open_a_session_and_sends_what_it_holds():
    """The template's box and the page's three rules for it: untouched it follows the default, a
    typed name rides on every read (so a changed Type keeps it), and an emptied one sends nothing."""
    from shiftlead.ui import app as ui

    root = Path(ui.__file__).parent
    html = (root / "templates" / "base.html").read_text()
    go = html.index('id="entrygo"')
    assert go < html.index('id="entryname" maxlength="32"') < html.index('id="entryline"')
    js = (root / "static" / "app.js").read_text()
    assert 'const typed = () => (named && nameBox.value.trim() ? nameBox.value : "");' in js
    assert "if (!named) nameBox.value = v.default" in js and 'nameBox.placeholder = v.default || "";' in js
    assert re.search(r"/api/entry/plan\?repo=.*\$\{q\}", js) and "name: typed(), op, wait: AO.OP_WAIT })" in js
    assert '$("#entrygo").disabled = !!v.name_why;' in js


def test_the_form_draws_priority_beside_type_with_medium_selected_and_both_ways_send_the_pick(tmp_path, monkeypatch):
    """§4.5a **Add entry…** (TD-851, built by TD-855): **Priority** — High · Medium · Low — beside Type, drawn
    as Type is with *Medium* selected and set again at each opening; **Hand to the techlead** carries the pick
    to `entry_add` as `entry.priority`, and **Open a session** names it in its start context."""
    from shiftlead import repoconfig
    from shiftlead.ui import app as ui

    root = Path(ui.__file__).parent
    html = (root / "templates" / "base.html").read_text()
    pick = html[html.index('aria-label="Priority"') : html.index("</div>", html.index('aria-label="Priority"'))]
    assert html.index('aria-label="Type"') < html.index('aria-label="Priority"') < html.index('id="entryhand"')
    assert re.findall(r'name="entrypriority" value="(\w+)"( checked)?', pick) == [
        ("high", ""),
        ("medium", " checked"),
        ("low", ""),
    ]
    js = (root / "static" / "app.js").read_text()
    assert 'dlg.querySelector("input[name=entrypriority][value=medium]").checked = true;' in js
    assert js.count("type: type(), priority: priority(),") == 2  # the hand and the session
    world(tmp_path)
    handed: list[dict] = []
    created: list[dict] = []
    c = client(monkeypatch, tmp_path, fake([], handed=handed, created=created))
    r = c.post("/api/entry/hand", json={"repo": "samscrape", "type": "debt", "priority": "low", "words": "w"})
    assert r.status_code == 200, r.text
    assert c.post("/api/entry/hand", json={"repo": "samscrape", "type": "debt", "words": "w"}).status_code == 200
    assert [kw["priority"] for kw in handed] == ["low", ""]  # absent: the host agent's *medium*
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "priority": "High", "words": ""})
    assert r.status_code == 200, r.text
    (kw,) = created
    assert kw["start_context"] == repoconfig.entry_text(
        *(repoconfig.ADDED_ENTRY[s] for s in repoconfig.ENTRY_SLOTS), moved=False
    )
    assert r.json()["text"].startswith("Add entry values — repo: samscrape, Type: debt, Priority: high,")
    bad = c.post("/api/entry/session", json={"repo": "samscrape", "type": "debt", "priority": "urgent"})
    assert bad.status_code == 400 and "not 'urgent'" in bad.json()["detail"] and len(created) == 1


def test_open_a_session_puts_the_persons_entry_md_after_the_packages_and_a_failed_listing_refuses(
    tmp_path, monkeypatch
):
    """Add entry's start context is the package's `entry.md`, then the person's layer additions (§4.8, TD-1016),
    and the create carries its parts by source beside it (§4.3 `start_parts`, TD-1017); a listing that fails
    refuses the press by name, and nothing starts."""
    from shiftlead import layers, repoconfig

    world(tmp_path, entries={"feature": "designer"})
    created: list[dict] = []
    manager = {"id": "ao-samscrape-manager-sam", "name": "manager-sam", "state": "idle", "team": "sam-grind"}
    c = client(monkeypatch, tmp_path, fake([manager], created=created))
    mine = layers.Layer(root=tmp_path / "l", kind="own", ref=None, commit="abc1234")
    monkeypatch.setattr(layers, "listing", lambda where, src: [mine])
    monkeypatch.setattr(layers, "read", lambda layer, rel: (f"mine {rel}\n", "sha"))
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "feature", "words": "x"})
    assert r.status_code == 200, r.text
    (kw,) = created
    package = repoconfig.entry_text(*(repoconfig.ADDED_ENTRY[s] for s in repoconfig.ENTRY_SLOTS), moved=False)
    assert kw["start_context"] == f"{package}\n\n{mine.head()}\n\nmine entry.md"
    assert kw["start_parts"] == [
        {"source": "package", "text": package},
        {"source": "layer", "path": f"{tmp_path}/l/shiftlead/entry.md", "commit": "abc1234", "root": f"{tmp_path}/l",
         "text": "mine entry.md"},
    ]  # fmt: skip

    def failed(where, src):
        raise layers.ListingError("agent-cadence's layer listing exited 2")

    monkeypatch.setattr(layers, "listing", failed)
    r = c.post("/api/entry/session", json={"repo": "samscrape", "type": "feature", "words": "x"})
    assert r.status_code == 409 and r.json()["detail"] == "agent-cadence's layer listing exited 2"
    assert len(created) == 1
