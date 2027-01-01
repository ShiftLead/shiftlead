"""Rule 14's readings of a worker extra (design §6 rule 14 *Scale with the work*, §4.4 *Team shape*; td-max,
TD-1546 slice 3): the shape samples a live extra as a member of its line's stage and never a held one; a live
extra that declared out of work while its PR waits on the reader reads *waiting on <reader>: #n*, the team neither
finished nor wound down; and a team whose kept members and live extras have declared, its extras held, winds down."""

from __future__ import annotations

from test_shape import NOW, _add, _entry, _team, _today

from sessionorc.models import ProgressEntry


async def test_the_shape_samples_a_live_extra_in_its_lines_stage_and_never_a_held_one(agent, tmp_path):
    from conftest import park_ticks
    from test_shape import _rec

    await park_ticks(agent)
    mgr, g1 = _team(agent, str(tmp_path / "repo"), [_entry("TD-1"), _entry("TD-2")])
    live = _rec("g1-4", lane=["free-pick"], repo=g1.repo, controllers=[mgr.id], scale={"line": "g1"})
    live.progress = [ProgressEntry(ref="TD-2")]
    held = _rec("g1-5", lane=["free-pick"], repo=g1.repo, controllers=[mgr.id], scale={"line": "g1"})
    held.state = "closed"
    _add(agent, live, held)
    assert agent._shape_pass(NOW) is True
    day = _today(agent)
    classes = {k: next(iter(v["minutes"])) for k, v in day["records"].items()}
    assert classes == {g1.id: "idle_with_work", live.id: "on_claim"}, (
        "the live extra is its line's; a closed one no one's"
    )
    assert day["records"][live.id]["stage"] == day["records"][g1.id]["stage"]
