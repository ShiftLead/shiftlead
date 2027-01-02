"""TD-3902, design §4.5d *Alerts and Also for you*: what needs the person and no card holds is on the Queue, under
**Alerts** (something has stopped until they act) or **Also for you**; the rows' places, their words, the counts, the
links to them."""

from __future__ import annotations

import ast
import inspect
import json
import shutil
import subprocess
from datetime import UTC, datetime

import pytest
from test_ui_press_draw import APP_JS, PROBE
from test_ui_queue import client, fake, queue

from sessionorc import agent_notify, notify
from shiftlead.ui import needs
from shiftlead.ui.inbox import NEEDS_YOU_ROWS, inbox_sections

pytestmark = pytest.mark.unit

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
AT = "2027-01-01T11:00:00+00:00"


def mail(mid: str, kind: str = "ask", **kw) -> dict:
    return {"id": mid, "from": "s1", "to": "person", "at": AT, "kind": kind, "text": "which one?", **kw}


def state(sid: str, row: str, **kw) -> dict:
    return {"id": f"{sid}:{row}", "sid": sid, "row": row, "at": AT, "text": row, "name": sid, **kw}


def placed(e: dict, section: str = "needs", stops: list[str] | None = None) -> str:
    out = {"needs": [], "steering": [], "fyi": [], "snoozed": []}
    out[section] = [dict(e)]
    needs.place(out, stops)
    (got,) = [x for rows in out.values() for x in rows]
    return got["home"]


# -- *Where each thing goes*, a test a line of the table ---------------------------------------------------------

ALERTS_LINES = [
    state("s", "permission"),
    state("s", "question"),
    state("s", "needs"),
    mail("m1"),
    mail("m2", outcome={"state": "blocked"}),
    mail("m3", "note", handed_row=True, outcome={"state": "blocked"}),
    state("s", "alarm"),
    state("h", "alarm_host"),
    state("h", "disk_low"),
    state("h", "memory_low"),
    state("h", "left_behind"),
    state("h", "room_wait"),
    state("h", "killed"),
    state("o", "ci_not_run"),
]
ALSO_LINES = [
    state("s", "stalled"),
    state("s", "limited"),
    state("s", "unpushed"),
    state("s", "idle_open"),
    state("s", "held_mail"),
    state("s", "cadence:lint"),
    state("s", "held"),
    state("r", "red_pr"),
    state("r", "fork_pr"),
    state("r", "login_pr"),
    state("r", "promote"),
    state("s", "notice"),
    state("t", "stuck"),
    state("p", "prefs"),
    {"id": "board:r:x", "row": "board", "kind": "todo", "at": AT},
    mail("m4", "note", owes=True),
]


@pytest.mark.parametrize("e", ALERTS_LINES, ids=lambda e: e.get("row") or e["id"])
def test_a_row_that_stops_someone_is_an_alert_from_the_first_draw(e):
    assert placed(e) == needs.ALERTS
    assert needs.BLOCK_WORDS[needs.kind_of(e)]


@pytest.mark.parametrize("e", ALSO_LINES, ids=lambda e: e.get("row") or e["id"])
def test_a_row_that_needs_the_person_otherwise_is_under_also_for_you(e):
    assert placed(e) == needs.ALSO
    assert needs.BLOCK_WORDS[needs.kind_of(e)]


def test_a_running_steer_is_under_also_for_you_and_a_paused_one_counted_there():
    assert placed(mail("m", "steer", bound="2027-01-02T00:00:00+00:00"), "steering") == needs.ALSO
    assert placed(mail("m", "steer", paused_at=AT)) == needs.ALSO


def test_a_card_keeps_its_rows_and_a_watch_item_on_none_is_fyi():
    assert placed({**state("s", "permission"), "home": needs.CARD}) == needs.CARD
    out = {"needs": [{"id": "b", "row": "board", "kind": "watch", "at": AT}], "steering": [], "fyi": [], "snoozed": []}
    needs.place(out, None)
    assert out["needs"] == [] and [e["id"] for e in out["fyi"]] == ["b"] and out["fyi"][0]["home"] == needs.NOTES


def test_a_restart_is_an_alert_only_while_in_stops_and_a_home_with_none_hides_nothing():
    e = {**state("s", "restart"), "id": "s:restart"}
    assert placed(e, stops=["s|restart"]) == needs.ALERTS
    assert placed(e, stops=[]) == needs.ALSO
    assert placed(e, stops=None) == needs.ALERTS


def test_a_snoozed_row_is_in_the_section_it_would_be_in():
    assert placed(state("s", "permission"), "snoozed") == needs.ALERTS
    assert placed(state("s", "stalled"), "snoozed") == needs.ALSO
    assert placed({**state("r", "promote"), "fyi": True}, "snoozed") == needs.NOTES


def test_every_kind_either_section_can_hold_has_a_word():
    assert set(NEEDS_YOU_ROWS) | needs.ALERT_KINDS | needs.SPLIT_KINDS <= set(needs.BLOCK_WORDS)
    assert needs.BLOCK_WORDS["permission"] == "Permission" and needs.BLOCK_WORDS["promote"] == "Go live"


def test_every_kind_the_phone_is_told_of_is_an_alert_or_the_split_one():
    """A new way of making a told row fails here until its kind is placed (§4.5d *What a phone is told of is always an
    alert, or on a card*)."""
    tree = ast.parse(inspect.getsource(agent_notify))
    makers, spells = set(), set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)):
            if call.func.id == "_Row":
                makers.add(fn.name)
            elif call.func.id == "row" and fn.name == "_notify_spell_rows":
                spells.add(call.args[3].value)
    assert makers == {
        "_notify_state_rows", "_notify_restart_rows", "_notify_mail_rows", "_person_rows", "_notify_spell_rows",
        "row", "_notify_killed_rows",
    }  # fmt: skip
    told = set(notify.STATE_KINDS) | spells | {"alarm", "ask", "blocked", "killed"}
    assert told <= needs.ALERT_KINDS
    assert {"restart"} == needs.SPLIT_KINDS


def test_the_numbers_add_up_to_count():
    sections = inbox_sections(
        [mail("m1"), mail("m2", "steer", paused_at=AT), mail("m3", "steer", bound="2027-01-02T00:00:00+00:00")],
        now=NOW,
        states=[state("s", "permission"), state("s", "stalled")],
    )
    assert sections["count"] == sections["alerts_n"] + sections["also_n"] + sections["queue_n"]
    assert sections["alerts_n"] == 2, "the ask and the permission"
    assert sections["also_n"] == 2, "the paused steer and stalled?; the running steer is in no number"


def test_a_snoozed_row_is_in_no_number():
    sections = inbox_sections([mail("m1", snoozed_until="2027-01-03T00:00:00+00:00")], now=NOW)
    assert (sections["count"], sections["alerts_n"], sections["also_n"]) == (0, 0, 0)
    assert needs.card_rows(sections)["snoozed"]


# -- the page and the links --------------------------------------------------------------------------------------


def app(monkeypatch, tmp_path, entries, q=None):
    return client(monkeypatch, tmp_path, fake(queue() if q is None else q, entries))


def test_the_sections_are_drawn_on_the_queue_and_the_rows_are_not_on_the_inbox(tmp_path, monkeypatch):
    c = app(monkeypatch, tmp_path, [mail("m-1", text="which database?")])
    page = c.get("/queue").text
    assert 'id="qalerts"' in page and 'data-need="m-1"' in page and "which database?" in page
    assert 'data-msg="m-1"' not in c.get("/inbox").text


def test_the_sections_are_drawn_while_the_queue_is_not_served(tmp_path, monkeypatch):
    c = client(monkeypatch, tmp_path, fake(None, [mail("m-1")]))
    assert 'data-need="m-1"' in c.get("/queue").text


def test_the_old_inbox_row_link_redirects_to_the_queue(tmp_path, monkeypatch):
    c = app(monkeypatch, tmp_path, [mail("m-1")])
    got = c.get("/inbox?row=m-1", follow_redirects=False)
    assert got.status_code == 303 and got.headers["location"] == "/queue?row=m-1"


def test_that_row_is_gone_is_read_only_where_it_ended(tmp_path, monkeypatch):
    c = app(monkeypatch, tmp_path, [mail("m-1")])
    assert "that row is gone" not in c.get("/queue?row=m-1").text
    assert "that row is gone" in c.get("/queue?row=m-9").text


def test_a_phones_link_is_to_the_queue():
    assert notify.row_path("s|restart") == "/queue?row=s%7Crestart"
    assert notify.MORE.endswith("open the Queue")
    assert needs.row_key("s|restart") == "s:restart" and needs.row_key("work:ao|x") == "work:ao|x"


@pytest.mark.parametrize(
    "row",
    [
        {"id": "m-1", "kind": "ask", "from": "g1", "from_name": "g1", "text": "Which?", "status": "open"},
        {"row": "stalled", "id": "g1:stalled", "sid": "g1", "name": "g1", "text": "quiet"},
        {"row": "red_pr", "id": "red_pr:r:1", "sid": "red_pr:r:1", "name": "r", "text": "red", "url": "u"},
        {"row": "board", "id": "b1", "kind": "decide", "text": "Ship it?", "board": "b", "key": "board:1"},
    ],
    ids=["ask", "stalled", "red_pr", "board"],
)
def test_a_card_of_the_two_sections_keeps_its_snooze_and_a_rows_own_card_has_none(row):
    """§4.5d *Alerts and Also for you*: **Snooze** stays, in these two sections alone, on the kinds that have it."""
    from shiftlead.ui.app import templates

    one = templates.get_template("queue_mail.html")
    ctx = {"section": "needs", "origin": "", "board_choices": [], "own": ""}
    e = {**row, "want": "do"}
    assert 'data-when="' in one.render(e=e, whole_folds=True, in_need=True, **ctx)
    assert 'data-when="' not in one.render(e=e, **ctx)


def drawn(e: dict, *, in_need: bool = True) -> str:
    """One row as a card of *Alerts* or *Also for you* draws it, or as an entry's card does (`in_need` off)."""
    from shiftlead.ui.app import templates

    ctx = {"section": "needs", "origin": "", "board_choices": [], "own": "", "whole_folds": True}
    return templates.get_template("queue_mail.html").render(e={**e, "want": "do"}, in_need=in_need, **ctx)


ASK = {"id": "m-1", "kind": "ask", "from": "g1", "from_name": "g1", "text": "Which?", "status": "open", "at": AT}
MAIL_ROWS = {
    "ask": ASK,
    "steer": {**ASK, "kind": "steer", "default": "go", "bound": 600},
    "orphaned": {**ASK, "orphaned": True},
    "blocked": {**ASK, "status": "closed", "outcome": {"state": "blocked", "text": "no key", "at": AT}},
    "answered": {**ASK, "status": "closed", "owes": True, "asker_gone_quiet": True},
    "handed": {**ASK, "handed_row": True, "holder_name": "s", "entry": {}, "outcome": {"state": "blocked"}},
    "handed stuck": {**ASK, "handed_row": True, "holder_name": "s", "entry": {}, "stuck": {"text": "stuck 1d"}},
    "digest": {**ASK, "kind": "note", "shows": "digest"},
    "act": {**ASK, "kind": "note", "shows": "act", "review": "each"},
}


@pytest.mark.parametrize("e", list(MAIL_ROWS.values()), ids=list(MAIL_ROWS))
def test_a_mail_row_of_the_two_sections_has_details_to_its_message_page(e):
    """§4.5d *The buttons*: **Details** is on a row that is mail and opens its message page; an entry's card has its
    own."""
    link = 'href="/inbox/m-1" title="the whole entry, with its thread">Details</a>'
    assert link in drawn(e)
    assert link not in drawn(e, in_need=False)


def test_a_row_that_is_no_mail_has_no_details():
    assert "Details</a>" not in drawn(state("g1", "stalled"))


FILLED_ELSEWHERE = {
    "allow": state("g1", "permission", call="c1"),
    "hand back": state("g1", "held_mail"),
    "reopen": state("g1", "unpushed"),
    "promote": state("r", "promote", repo="r", sha="a" * 40),
    "accept": state("p", "prefs"),
}


@pytest.mark.parametrize("e", list(FILLED_ELSEWHERE.values()), ids=list(FILLED_ELSEWHERE))
def test_no_control_of_the_two_sections_is_filled(e):
    """§4.5d *The buttons*: a recommended answer alone is filled, so nothing urges an **Allow**."""
    assert "primary" not in drawn(e)


def test_an_allow_is_outlined_in_the_sections_and_filled_on_a_rows_own_card():
    e = FILLED_ELSEWHERE["allow"]
    assert 'class="btn sm" data-act="allow"' in drawn(e)
    assert 'class="btn sm primary" data-act="allow"' in drawn(e, in_need=False)


def test_a_boards_done_is_not_drawn_as_a_recommended_answer_in_the_sections():
    e = {"row": "board", "id": "b1", "kind": "act", "text": "Do it", "board": "b", "key": "board:1"}
    assert "answer rec" not in drawn(e)
    assert "answer rec" in drawn(e, in_need=False)


def test_a_board_line_asked_early_is_under_every_row_that_counts():
    early = {"id": "board:r:x", "row": "board", "kind": "decide", "early": True, "at": "2027-01-01T11:30:00+00:00"}
    sections = inbox_sections([], states=[state("s", "stalled", at="2027-01-01T09:00:00+00:00")], now=NOW)
    sections["needs"].append({**early, "home": "also"})
    rows = needs.card_rows(sections)["also"]
    assert [e["id"] for _section, e in rows] == ["s:stalled", "board:r:x"]


def test_a_promote_row_is_in_no_number_of_the_inbox():
    """§4.5d *Between this build and TD-3904*: the Inbox draws no promote row, so neither its FYI number nor its
    *Snoozed (n)* counts one."""
    from shiftlead.ui import needs
    from shiftlead.ui.inbox import inbox_sections

    promote = {"row": "promote", "id": "promote:r", "sid": "promote:r", "fyi": True, "at": "", "text": "main +1"}
    assert inbox_sections([], states=[promote])["fyi_n"] == 0
    assert needs.inbox_snoozed({"snoozed": [{**promote, "home": "notes"}, {"id": "m-1", "home": "also"}]}) == 0


def test_a_running_steer_that_counts_for_nothing_is_under_every_row_that_counts():
    sections = inbox_sections(
        [mail("m-s", "steer", bound=864000)], states=[state("s", "stalled", at="2027-01-01T09:00:00+00:00")], now=NOW
    )
    rows = needs.card_rows(sections)["also"]
    assert [e["id"] for _section, e in rows] == ["s:stalled", "m-s"]  # the older counted row, then the steer
    assert [needs.record(section, e, NOW)["counted"] for section, e in rows] == [True, False]


def test_a_repo_whose_promote_row_is_in_also_for_you_has_no_line():
    sections = inbox_sections([], states=[state("r", "promote", repo="a")], now=NOW)
    assert needs.card_rows(sections)["also"]
    assert needs.promote_lines(sections) == []


# -- the sections' script, under node ----------------------------------------------------------------------------

CASES = r"""
global.CSS = { escape: (s) => s };
const card = (key, attrs) => h("div", "qcard qneed", { "data-need": key, ...attrs });
const more = () => h("button", "qneedmore", {});
const foot = () => h("div", "qhiddenline", {}, [h("span", "qhiddenn", {})]);
const sec = (id, cards, extra) => h("section", "qneeds", { id }, [h("div", "qcards", {}, cards), ...(extra || [])]);
const box = (alerts, also) =>
  h("div", "", { id: "qneedsbox" }, [sec("qalerts", alerts), sec("qalso", also, [more(), foot()])]);
const rows = () => box([card("al", { "data-repos": "b", "data-find": "disk", "data-counted": "" })], [
  card("a1", { "data-repos": "a", "data-find": "apple", "data-counted": "" }),
  card("b1", { "data-repos": "b", "data-find": "berry", "data-counted": "" }),
  card("b2", { "data-repos": "b", "data-find": "berry steer" }),
  card("b3", { "data-repos": "b", "data-find": "berry", "data-counted": "", "data-snoozed": "" }),
  card("a2", { "data-repos": "a", "data-find": "apple", "data-counted": "" }),
  card("a3", { "data-repos": "a", "data-find": "apple", "data-counted": "" }),
  card("a4", { "data-repos": "a", "data-find": "apple", "data-counted": "" })]);
const read = (picks, served) => {
  const r = rows();
  AO.qNeedsPick(r, { team: [], find: "", filter: "", ...picks }, { ta: "a" }, served);
  const also = r.querySelector("#qalso");
  return { off: AO.qNeedCards(r).filter((e) => e.classList.contains("qoff")).map((e) => e.dataset.need),
    over: AO.qNeedCards(also).filter((e) => e.classList.contains("qover")).map((e) => e.dataset.need),
    foot: also.querySelector(".qhiddenline").hidden ? 0 : Number(also.querySelector(".qhiddenn").textContent),
    more: also.querySelector(".qneedmore").hidden ? "" : also.querySelector(".qneedmore").textContent };
};
out.none = read({}, true);
out.team = read({ team: ["ta"] }, true);
out.find = read({ find: "apple" }, true);
out.needs = read({ filter: "needs-you" }, true);
out.unserved = read({ team: ["ta"], find: "apple" }, false);
out.diff = AO.qNeedsDiff(box([card("al")], [card("a1")]), box([card("al"), card("new")], [card("b1")]));
// ended: one by the person's press, one snoozed, one the picks hide; arrived: two, one the picks hide
const picked = card("h", {});
picked.classList.toggle("qoff", true);
const mine = card("mine", { "data-own": "1" }), snoozed = card("z", { "data-snoozed": "" });
out.ended = AO.qNeedsDiff(box([card("al"), mine], [snoozed, picked]),
  box([], [card("new", { "data-repos": "a" }), card("other", { "data-repos": "b" })]),
  (el) => AO.qNeedOff(el, { team: ["ta"], find: "", filter: "" }, { ta: "a" }, true));
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def got(tmp_path_factory) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    probe = tmp_path_factory.mktemp("needs") / "needs_probe.js"
    probe.write_text(PROBE.split("// ---- fixtures")[0] + "const out = {};\n" + CASES)
    run = subprocess.run(["node", str(probe), str(APP_JS)], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_no_chip_find_or_needs_you_hides_an_alert(got):
    assert not any("al" in got[k]["off"] for k in ("none", "team", "find", "needs"))


def test_a_team_picked_hides_the_rest_of_also_and_counts_the_counted_ones(got):
    assert got["team"]["off"] == ["b1", "b2", "b3"]
    assert got["team"]["foot"] == 1  # neither the uncounted steer nor the snoozed row


def test_a_find_hides_and_counts_nothing_and_needs_you_hides_no_row(got):
    assert got["find"]["off"] == ["b1", "b2", "b3"] and got["find"]["foot"] == 0
    assert got["needs"]["off"] == [] and got["needs"]["foot"] == 0


def test_also_for_you_folds_past_three_and_no_pick_applies_while_the_queue_is_not_served(got):
    assert got["none"]["over"] == ["a2", "a3", "a4"] and got["none"]["more"] == "+3 more"
    assert got["unserved"]["off"] == [] and got["unserved"]["foot"] == 0


def test_an_alert_that_arrives_is_told_apart_from_a_new_row_of_also(got):
    assert got["diff"] == {"alerts": 1, "asks": 1, "gone": ["a1"], "done": 1}
    # a row ended by the person's own press is never *gone*; a snoozed or hidden one is done for nobody
    assert got["ended"] == {"alerts": 0, "asks": 1, "gone": ["al", "z", "h"], "done": 1}


def test_a_section_holding_only_snoozed_rows_is_that_line_alone(tmp_path, monkeypatch):
    html = app(monkeypatch, tmp_path, [mail("m-1", snoozed_until="2099-01-03T00:00:00+00:00")]).get("/queue").text
    section = html[html.index('id="qalerts"') : html.index('id="qreview"')]
    assert "1 snoozed, back" in section and ">Alerts</span>" not in section
