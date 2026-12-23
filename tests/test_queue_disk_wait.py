"""TD-3462 (TD-3383's build), design §4.4 *A holder a full disk stops is not stalled*, §4.5a *Queue card: waiting for
disk space*, §4.5 screen 12 *The ticket card*, §4.7 `ao rank --list`: a claimed row that would read *stalled* for an
idle holder reads *waiting for disk space* while the holder's host is in a full spell, and for a holder the spell
stopped, ten minutes after it while the line for that rest has not gone in. The word gives its card nothing."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from test_queue import NOW, _by_id, _cards, _rec
from test_queue_every import home  # noqa: F401 — the home whose Queue is read
from test_queue_holder_rest import A_MINUTE, AN_HOUR, _holder, _q, _two
from test_queue_with_you import _mine

from sessionorc import queue
from sessionorc.models import Session
from shiftlead import cli
from shiftlead.cardtext import card_text
from shiftlead.ui import ticket
from shiftlead.ui.common import _clock, disk_title, templates
from shiftlead.ui.queue import queue_view

pytestmark = pytest.mark.unit

WORD = "waiting for disk space"
HOST = "kmaster"


def _at(ago: timedelta) -> str:
    return (NOW - ago).isoformat()


def _spell(since: timedelta, until: timedelta | None = None) -> dict[str, str]:
    """A spell begun `since` before NOW, open unless it ended `until` before it."""
    return {"since": _at(since), **({} if until is None else {"until": _at(until)})}


OPEN = {HOST: [_spell(timedelta(minutes=30))]}


def _stuck(root: str, *refs: str, rest: timedelta = timedelta(minutes=20), rid: str = "w", **kw: Any) -> Session:
    """An unattended idle holder whose rest (`agent_common.stage_rest`) began `rest` before NOW, on `HOST`."""
    s = _holder(root, *refs, idle=rest, rid=rid, **kw)
    s.host, s.created = HOST, _at(rest + AN_HOUR)
    return s


def _read(tmp_path, recs, disk=OPEN, red: bool = False, questions=(), **kw) -> dict[str, dict[str, Any]]:
    root, r = _two(tmp_path)
    if red:
        r["prs"]["open"] = [{"number": 7, "branch": "td1-x", "checks": "red", "red_since": _at(timedelta(days=3))}]
    got = recs(root)
    return _by_id(_cards({root: r}, got, questions=list(questions), disk_full=disk, host=HOST, **kw))


def _word(tmp_path, recs, **kw) -> str:
    return _read(tmp_path, recs, **kw)["r#TD-001"]["top"]["state"]


def test_in_an_open_spell_the_row_waits_and_gives_its_card_nothing(tmp_path):
    c = _read(tmp_path, lambda root: [_stuck(root)])["r#TD-001"]
    assert c["top"]["state"] == WORD and c["status"] not in ("stalled", "needs you")
    assert c["stalled_holder"] is None
    disk = c["top"]["holder"]["disk"]
    assert disk == {"host": HOST, "since": OPEN[HOST][0]["since"], "until": None}
    title = disk_title(c["top"]["holder"])
    assert title == (
        f"{HOST}'s temporary disk is full since {_clock(disk['since'])}; the session is nudged once there is space"
        " · open w"
    )


def test_another_hosts_spell_leaves_it_stalled(tmp_path):
    assert _word(tmp_path, lambda root: [_stuck(root)], disk={"other": OPEN[HOST]}) == "stalled"


def test_a_holder_in_a_turn_or_not_yet_stalled_reads_held_by(tmp_path):
    assert _word(tmp_path, lambda root: [_stuck(root, state="working")]) == "held by w"
    assert _word(tmp_path, lambda root: [_stuck(root, rest=A_MINUTE)]) == "held by w"


def test_after_the_spell_it_keeps_the_word_until_its_line_is_in(tmp_path):
    disk = {HOST: [_spell(timedelta(minutes=30), timedelta(minutes=4))]}
    assert _word(tmp_path, lambda root: [_stuck(root)], disk=disk) == WORD

    def nudged(sent: bool, rest_ago: timedelta = timedelta(minutes=20)):
        def made(root):
            s = _stuck(root)
            s.stage_nudge = {"rest": _at(rest_ago), "tried_at": _at(A_MINUTE)}
            if sent:
                s.stage_nudge["sent_at"] = _at(A_MINUTE)
            return [s]

        return made

    assert _word(tmp_path, nudged(True), disk=disk) == "stalled"
    assert _word(tmp_path, nudged(False), disk=disk) == WORD  # a try is no line
    assert _word(tmp_path, nudged(True, timedelta(hours=3)), disk=disk) == WORD  # an earlier rest's line


@pytest.mark.parametrize("over", [timedelta(minutes=10), timedelta(minutes=11)], ids=["ten", "eleven"])
def test_ten_minutes_after_the_spell_it_reads_stalled(tmp_path, over):
    disk = {HOST: [_spell(timedelta(minutes=40), over)]}
    assert _word(tmp_path, lambda root: [_stuck(root, rest=timedelta(minutes=30))], disk=disk) == "stalled"


def test_a_rest_two_minutes_before_the_spell_is_the_spells_and_an_earlier_one_is_not(tmp_path):
    disk = {HOST: [_spell(timedelta(minutes=30), timedelta(minutes=4))]}
    at_lead = timedelta(minutes=32)
    assert _word(tmp_path, lambda root: [_stuck(root, rest=at_lead)], disk=disk) == WORD
    assert _word(tmp_path, lambda root: [_stuck(root, rest=at_lead + timedelta(seconds=1))], disk=disk) == "stalled"


def test_the_close_of_its_own_question_is_part_of_the_rest(tmp_path):
    """TD-3459's reader, as the stage pass reads it: a question about the entry answered in the spell puts the rest
    in it, though the session's own instants are older."""
    disk = {HOST: [_spell(timedelta(minutes=30), timedelta(minutes=4))]}

    def recs(root):
        s = _stuck(root, rest=timedelta(hours=2))
        s.outbox = [_q("TD-001", closed=timedelta(minutes=20))]
        return [s]

    assert _word(tmp_path, recs, disk=disk) == WORD


def test_a_stalled_query_holder_reads_stalled_in_a_spell(tmp_path):
    assert _word(tmp_path, lambda root: [_stuck(root, state="stalled?")]) == "stalled"


def test_a_second_stuck_holder_no_spell_explains_reads_stalled(tmp_path):
    def recs(root):
        other = _stuck(root, rid="v")
        other.host = "quiet"
        return [_stuck(root), other]

    assert _word(tmp_path, recs) == "stalled"

    def both(root):
        return [_stuck(root), _stuck(root, rid="v")]

    assert _word(tmp_path, both) == WORD


def test_a_red_pr_of_such_a_holder_is_not_being_fixed(tmp_path):
    assert _word(tmp_path, lambda root: [_stuck(root)], red=True) == WORD

    def with_the_person(root):
        mine = _mine("p", root, "TD-001")
        return [_stuck(root), mine]

    assert _word(tmp_path, with_the_person, red=True) == "#7 failing"


def test_ao_card_prints_the_word(tmp_path):
    c = _read(tmp_path, lambda root: [_stuck(root)])["r#TD-001"]
    assert any(WORD in ln for ln in card_text({"card": c}))


def test_ao_rank_list_prints_the_word(tmp_path, monkeypatch, capsys):
    cards = list(_read(tmp_path, lambda root: [_stuck(root)]).values())
    monkeypatch.setattr(cli, "call_sync", lambda rpc, **kw: {"cards": cards})
    assert cli.main(["rank", "--list"]) == 0
    lines = {ln.split()[1]: ln for ln in capsys.readouterr().out.splitlines()}
    assert lines["r#TD-001"].endswith(WORD) and WORD not in lines["r#TD-002"]


def test_the_row_draws_the_word_as_a_link_to_the_holder_with_its_hover(tmp_path):
    top = _read(tmp_path, lambda root: [_stuck(root)])["r#TD-001"]["top"]
    html = str(templates.env.get_template("queue_row.html").module.row({**top, "depth": 1}))
    title = disk_title(top["holder"]).replace("'", "&#39;")
    assert f'<a class="qstate s-disk" href="/focus/w" title="{title}">' in html
    assert f">{WORD}</a>" in html and "stalled" not in html
    assert 'class="qpill mono"' in html  # the holder's pill stays beside it


def test_an_ended_spells_hover_says_was_full_until():
    holder = {"name": "w", "disk": {"host": HOST, "since": _at(AN_HOUR), "until": _at(A_MINUTE)}}
    assert f"temporary disk was full until {_clock(holder['disk']['until'])};" in disk_title(holder)


def test_the_tickets_block_says_it_in_grey_and_a_card_that_asks_counts_it_under_way(tmp_path):
    root, r = _two(tmp_path)
    q = _cards({root: r}, [_stuck(root)], disk_full=OPEN, host=HOST)
    c = next(c for c in queue_view(q, NOW)["in_progress"] if c["id"] == "r#TD-001")
    b = ticket.block(c)
    assert (b["word"], b["css"], b["read"]) == ("Waiting for disk space", "waiting", "r#TD-001")
    assert b["lines"] == [{"text": "w", "href": "/focus/w", "title": disk_title(c["top"]["holder"])}]
    assert ticket.under_way(c, b["read"]) is None
    asked = {**c, "status": "needs you"}
    assert ticket.block(asked)["word"] == "You"
    assert ticket.under_way(asked)["one"] == {"show": c["top"]["show"], "word": WORD}


# -- a spell begun or ended moves the Queue due ------------------------------------------------------------------


async def test_a_spell_begun_or_ended_is_drawn_at_the_next_tick(home):  # noqa: F811
    await home._queue_pass(NOW)
    soon = NOW + timedelta(seconds=1)
    assert not home._queue_due(soon)
    home._full_spells = [{"since": NOW.isoformat()}]
    assert home._queue_due(soon)
    await home._queue_pass(soon)
    assert not home._queue_due(soon + timedelta(seconds=1))
    home._full_spells = [{"since": NOW.isoformat(), "until": soon.isoformat()}]
    assert home._queue_due(soon + timedelta(seconds=1))


def test_a_claim_of_no_stuck_holder_is_untouched_by_a_spell(tmp_path):
    root, r = _two(tmp_path)
    c = _by_id(_cards({root: r}, [_rec("w", root, "TD-001")], disk_full=OPEN, host=HOST))["r#TD-001"]
    assert c["top"]["state"] == "held by w"
    assert queue.spells_key({}) == frozenset()
