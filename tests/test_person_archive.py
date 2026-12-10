"""The person inbox sheds its own (design §4.10 *The person inbox sheds its own*, rules 1 and 3, TD-2593; built by
TD-2639): an FYI nothing else keeps ages into the archive 7 days after it landed, the `system` FYIs are capped at 300
with the oldest moving to the archive, the archive keeps a month's file 90 days past its month's end, and
`ao inbox --old` reads it — the person's read alone."""

from __future__ import annotations

import json
import os
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import agent_mail, mail, paths, store
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, SYSTEM, MailEntry

UI = pathlib.Path(__file__).parents[1] / "src" / "shiftlead" / "ui"


def iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def note(mid: str, at: datetime, *, from_: str = "ao-w1", kind: str = "note", **kw) -> MailEntry:
    e = MailEntry(id=mid, from_=from_, to=[PERSON], at=iso(at), kind=kind, text=f"text of {mid}")
    for k, v in kw.items():
        setattr(e, k, v)
    return e


def ids(entries) -> list[str]:
    return [e.id if isinstance(e, MailEntry) else e["id"] for e in entries]


# -- rule 3: the age ----------------------------------------------------------------------------------------------


async def test_an_fyi_a_week_old_leaves_for_the_archive_and_one_a_minute_short_stays(agent):
    now = datetime.now(UTC)
    agent.person_inbox[:] = [
        note("m-old", now - timedelta(days=7, minutes=1)),
        note("m-young", now - timedelta(days=7) + timedelta(minutes=1)),
        note("m-reply", now - timedelta(days=8), kind="reply"),
    ]
    await agent._sweep_mail(now)
    assert ids(agent.person_inbox) == ["m-young"]
    assert ids(agent.person_store.load()) == ["m-young"]  # saved
    got = agent.person_archive.read(30, now)
    assert sorted(ids(got)) == ["m-old", "m-reply"]
    assert {d["why"] for d in got} == {"age"}
    assert all(d["archived_at"] == iso(now) for d in got)
    assert agent.person_archive.week(now) == 2


async def test_open_owed_and_blocked_entries_stay_at_any_age(agent):
    now = datetime.now(UTC)
    old = now - timedelta(days=60)
    agent.person_inbox[:] = [
        note("m-ask", old, kind="ask"),  # open
        note("m-owes", old, kind="ask", closed_reason="replied"),  # answered, owing an outcome
        note("m-blocked", old, outcome={"state": "blocked", "text": "waiting on a key"}),  # unanswered blocked
    ]
    assert agent.person_inbox[1].owes_for(session_inbox=False)
    await agent._sweep_mail(now)
    assert sorted(ids(agent.person_inbox)) == ["m-ask", "m-blocked", "m-owes"]
    assert agent.person_archive.read(90, now) == []


async def test_an_open_recommend_and_an_open_wait_never_age_into_the_archive(agent, monkeypatch):
    # a director's `recommend` sits under a question still open, and its `watch` waits on refs still open (§4.10
    # rule 3, §4.9b *What closes them*, TD-1934): the age passes each over until it closes. A person's read sets no
    # `read_at`, so neither carries one and nothing but its `shows` keeps it. A closed wait, and an unread director
    # `fyi` a month old, are aged as any FYI.
    monkeypatch.setattr(mail, "MAIL_RETENTION", None)
    now = datetime.now(UTC)
    old = now - timedelta(days=30)
    agent.person_inbox[:] = [
        note("m-rec", old, from_="ao-director", shows="recommend", joins="m-q"),
        note("m-wait", old, from_="ao-director", shows="watch", about="TD-1"),
        note("m-fyi", old, from_="ao-director", shows="fyi"),
    ]
    for e in agent.person_inbox:
        assert agent_mail.kept_since(e, inbox=True) is None  # only `shows` can keep them
    await agent._sweep_mail(now)
    assert ids(agent.person_inbox) == ["m-rec", "m-wait"]
    assert ids(agent.person_archive.read(90, now)) == ["m-fyi"]
    assert agent_mail.person_fyi_kept(agent.person_inbox[1])
    assert not agent_mail.person_fyi_kept(note("m-done", old, from_="ao-director", shows="watch", closed_reason="done"))


async def test_a_closed_question_is_pruned_at_twelve_hours_and_never_archived(agent):
    now = datetime.now(UTC)
    landed = now - timedelta(days=9)
    agent.person_inbox[:] = [
        note("m-closed", landed, kind="ask", closed_reason="declined", closed_at=iso(now - timedelta(hours=13))),
        note("m-fresh", landed, kind="ask", closed_reason="declined", closed_at=iso(now - timedelta(hours=1))),
    ]
    await agent._sweep_mail(now)
    assert ids(agent.person_inbox) == ["m-fresh"]  # its 12 hours run from the close, not from `at`
    assert agent.person_archive.read(90, now) == []


async def test_the_age_runs_with_no_retention_set(agent, monkeypatch):
    monkeypatch.setattr(mail, "MAIL_RETENTION", None)
    now = datetime.now(UTC)
    agent.person_inbox[:] = [note("m-old", now - timedelta(days=8)), note("m-new", now)]
    await agent._sweep_mail(now)
    assert ids(agent.person_inbox) == ["m-new"]
    assert ids(agent.person_archive.read(30, now)) == ["m-old"]


async def test_a_failed_append_raises_nothing_and_the_entry_stays(agent):
    now = datetime.now(UTC)
    agent.person_inbox[:] = [note("m-old", now - timedelta(days=8))]

    def broken(*a, **kw):
        raise OSError("disk full")

    agent.person_archive.append = broken
    await agent._sweep_mail(now)  # logged, never raised
    assert ids(agent.person_inbox) == ["m-old"]  # for the next sweep


async def test_the_archive_is_synced_before_the_person_inbox_is_saved(agent, monkeypatch):
    """TD-2597's *Done when*, once both builds are in: the archive's file and its directory are synced before the
    person inbox's own save, so a crash between them leaves an entry in both and never in neither."""
    now = datetime.now(UTC)
    agent.person_inbox[:] = [note("m-old", now - timedelta(days=8))]
    seen: list[str] = []
    archive_dir = paths.person_archive_dir()
    real_fsync, real_dir, real_save = os.fsync, store._fsync_dir, agent.person_store.save

    def fsync(fd):
        if pathlib.Path(os.readlink(f"/proc/self/fd/{fd}")).parent == archive_dir:  # its month file
            seen.append("archive file")
        return real_fsync(fd)

    def fsync_dir(path):
        if pathlib.Path(path) == archive_dir:
            seen.append("archive dir")
        return real_dir(path)

    def save(entries):
        seen.append("person inbox")
        return real_save(entries)

    monkeypatch.setattr(store.os, "fsync", fsync)
    monkeypatch.setattr(store, "_fsync_dir", fsync_dir)
    monkeypatch.setattr(agent.person_store, "save", save)
    await agent._sweep_mail(now)
    assert seen[:3] == ["archive file", "archive dir", "person inbox"], seen


# -- rule 1: the cap -----------------------------------------------------------------------------------------------


async def test_the_301st_system_fyi_moves_the_oldest_to_the_archive(agent):
    now = datetime.now(UTC)
    start = now - timedelta(days=2)
    session_note = note("m-session", start - timedelta(hours=1))  # older than every system note
    system = [note(f"m-s{i:03}", start + timedelta(minutes=i), from_=SYSTEM) for i in range(300)]
    agent.person_inbox[:] = [session_note, *system]
    agent._system_note(PERSON, "The home says one more thing.", fold=None)
    held = ids(agent.person_inbox)
    assert len([e for e in agent.person_inbox if e.from_ == SYSTEM]) == 300
    assert "m-s000" not in held and "m-s001" in held and "m-session" in held  # a session's note is never capped
    assert agent.person_inbox[-1].text == "The home says one more thing."
    got = agent.person_archive.read(1, datetime.now(UTC))
    assert ids(got) == ["m-s000"] and got[0]["why"] == "cap"
    assert ids(agent.person_store.load()) == held  # in the same save


async def test_the_cap_passes_over_kept_entries_and_files_the_note_when_the_append_fails(agent):
    now = datetime.now(UTC)
    blocked = note("m-blocked", now - timedelta(days=3), from_=SYSTEM, outcome={"state": "blocked", "text": "x"})
    system = [note(f"m-s{i:03}", now - timedelta(days=2, minutes=-i), from_=SYSTEM) for i in range(299)]
    agent.person_inbox[:] = [blocked, *system]
    agent._system_note(PERSON, "one over", fold=None)
    assert "m-blocked" in ids(agent.person_inbox) and "m-s000" not in ids(agent.person_inbox)

    def broken(*a, **kw):
        raise OSError("disk full")

    agent.person_archive.append = broken
    agent._system_note(PERSON, "another over", fold=None)  # filed without the move, nothing raised
    assert agent.person_inbox[-1].text == "another over"
    assert "m-s001" in ids(agent.person_inbox)


async def test_the_answered_for_you_notes_take_the_cap(agent):
    """The home's two direct `system` appends file through the same helper (§4.10 rule 1)."""
    import inspect

    from sessionorc import agent_hook

    src = inspect.getsource(agent_hook)
    assert "self.person_inbox.append(" not in src
    assert src.count("self._file_person_system(note)") == 2


# -- the archive itself --------------------------------------------------------------------------------------------


def test_the_archive_keeps_a_month_ninety_days_past_its_end(tmp_path):
    arch = store.PersonArchive(tmp_path / "a", now=datetime(2026, 12, 9, tzinfo=UTC))
    (tmp_path / "a").mkdir()
    for name in ("2026-08.jsonl", "2026-09.jsonl", "2026-12.jsonl", "notes.jsonl"):
        (tmp_path / "a" / name).write_text("")
    # August ended 2026-09-01: more than 90 days before 2026-12-09; September ended 2026-10-01, 69 days before
    gone = arch.prune(datetime(2026, 12, 9, tzinfo=UTC))
    assert [p.name for p in gone] == ["2026-08.jsonl"]
    assert sorted(p.name for p in (tmp_path / "a").iterdir()) == ["2026-09.jsonl", "2026-12.jsonl", "notes.jsonl"]


def test_a_crash_duplicated_line_is_read_once_and_a_bad_line_is_skipped(tmp_path):
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    arch = store.PersonArchive(tmp_path, now=now)
    e = note("m-1", now - timedelta(days=8))
    arch.append([e], "age", now - timedelta(hours=2))
    arch.append([e], "age", now - timedelta(hours=1))  # the same entry again: a crash before the inbox's save
    with open(tmp_path / "2026-12.jsonl", "a") as f:
        f.write("{not json\n")
    arch.append([note("m-2", now - timedelta(days=9))], "cap", now)
    got = arch.read(30, now)
    assert ids(got) == ["m-2", "m-1"]  # newest first, each id once
    assert got[1]["archived_at"] == iso(now - timedelta(hours=1))  # the latest line
    assert store.PersonArchive(tmp_path, now=now).week(now) == 2  # rebuilt at start, each id once


def test_a_line_with_no_archive_time_is_skipped_and_the_archive_still_opens(tmp_path):
    # a line that parses and has an id but no `archived_at` raised KeyError past the reads and the constructor,
    # so one such line in this or last month's file stopped the host agent starting
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    (tmp_path / "2026-12.jsonl").write_text(json.dumps({"id": "m-bare", "why": "age"}) + "\n")
    arch = store.PersonArchive(tmp_path, now=now)  # opens
    arch.append([note("m-1", now - timedelta(days=8))], "age", now)
    assert ids(arch.read(30, now)) == ["m-1"]
    assert store.PersonArchive(tmp_path, now=now).week(now) == 1


def test_an_append_after_a_torn_write_starts_a_line_of_its_own(tmp_path):
    # a torn write leaves a tail with no newline; the next append's first entry must not be glued to it
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    arch = store.PersonArchive(tmp_path, now=now)
    arch.append([note("m-1", now - timedelta(days=8))], "age", now - timedelta(hours=1))
    with open(tmp_path / "2026-12.jsonl", "a") as f:
        f.write('{"id": "m-torn", "archiv')  # the tail of a write cut short
    arch.append([note("m-2", now - timedelta(days=8)), note("m-3", now - timedelta(days=8))], "age", now)
    assert sorted(ids(arch.read(30, now))) == ["m-1", "m-2", "m-3"]
    lines = (tmp_path / "2026-12.jsonl").read_text().splitlines()
    assert lines[1] == '{"id": "m-torn", "archiv'  # the torn tail stands alone, skipped by every read
    arch.append([note("m-4", now)], "age", now)  # a file that ends in a newline gets none added
    assert "" not in (tmp_path / "2026-12.jsonl").read_text().splitlines()


def test_the_week_counts_age_and_cap_and_never_a_fold(tmp_path):
    now = datetime(2026, 12, 2, tzinfo=UTC)
    arch = store.PersonArchive(tmp_path, now=now)
    arch.append([note("m-a", now)], "age", now - timedelta(days=1, hours=1))
    arch.append([note("m-c", now)], "cap", now - timedelta(days=2))  # last month's file
    arch.append([note("m-f", now)], "fold", now)
    arch.append([note("m-x", now)], "age", now - timedelta(days=8))  # older than the week
    assert arch.week(now) == 2
    assert store.PersonArchive(tmp_path, now=now).week(now) == 2  # this month's and last month's files
    assert ids(arch.read(1, now)) == ["m-f"]  # `--days` bounds the read
    assert len(arch.read(30, now)) == 4


# -- `ao inbox --old` ----------------------------------------------------------------------------------------------


async def test_inbox_old_lists_newest_first_and_is_refused_under_a_session(agent, tmp_path):
    now = datetime.now(UTC)
    agent.person_archive.append([note("m-older", now - timedelta(days=9))], "age", now - timedelta(days=2))
    agent.person_archive.append([note("m-newer", now - timedelta(days=8), from_=SYSTEM)], "cap", now)
    async with LocalClient() as person:
        got = await person.call("inbox_old", days=30)
        assert got["days"] == 30 and ids(got["entries"]) == ["m-newer", "m-older"]
        assert [e["why"] for e in got["entries"]] == ["cap", "age"]
        assert got["entries"][0]["from_role"] and got["entries"][0]["archived_at"]
        assert (await person.call("inbox_old", days=1))["entries"][0]["id"] == "m-newer"
        with pytest.raises(AgentError, match="whole number"):
            await person.call("inbox_old", days=0)
        d = tmp_path / "w"
        d.mkdir()
        made = await person.call(
            "create", name="w", dir=str(d), adapter="agentshell", argv=["bash", "--norc"], unattended=True
        )
        w = made["id"]
        async with LocalClient(caller=w) as c:
            with pytest.raises(AgentError, match="cannot read the person inbox's archive"):
                await c.call("inbox_old")
        await person.call("kill", id=w)


def test_ao_inbox_old_prints_each_entry_with_its_archive_line(monkeypatch, capsys):
    from shiftlead import cli

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    asked = {}
    entry = {
        "id": "m-1", "from": "system", "from_role": "system", "to": ["person"], "kind": "note",
        "at": "2026-12-01T10:00:00Z", "text": "the home said", "archived_at": "2026-12-08T10:00:00Z", "why": "age",
    }  # fmt: skip

    def call(rpc, **kw):
        asked[rpc] = kw
        return {"days": kw["days"], "entries": [entry] if kw["days"] > 1 else []}

    monkeypatch.setattr(cli, "call_sync", call)
    assert cli.main(["inbox", "--old"]) == 0
    out = capsys.readouterr().out
    assert asked["inbox_old"] == {"days": 30}
    assert "[system] system · m-1 · note · 2026-12-01T10:00:00Z · archived 2026-12-08 · age" in out
    assert "  the home said" in out
    assert cli.main(["inbox", "--old", "--days", "1"]) == 0
    assert "nothing in the archive for the last 1 days" in capsys.readouterr().out
    assert cli.main(["inbox", "--old", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["entries"][0]["why"] == "age"
    assert cli.main(["inbox", "--days", "3"]) == 2  # --days bounds --old alone


def test_inbox_old_is_the_persons_own_and_a_node_forwards_it():
    from sessionorc import modes

    assert "inbox_old" in mail.PERSON_ONLY
    assert "inbox_old" in modes.MAILBOX and "inbox_old" in modes.FORWARDED


# -- the page -------------------------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("n", [0, 4])
def test_the_fyi_heading_draws_the_archive_line_while_the_week_holds_one(n, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    from shiftlead.ui.app import counts_of, templates
    from shiftlead.ui.inbox import inbox_sections

    got = inbox_sections([], now=datetime(2026, 12, 9, tzinfo=UTC), archived_week=n)
    assert got["archived_week"] == n and counts_of(got, None)["archived_week"] == n
    html = templates.get_template("inbox.html").render(
        sections=got, person_needs=0, person_fyi=0, host="kmaster", active="Inbox",
        agent_down=False, volatile=False, usage={},
    )  # fmt: skip
    line = html.split('id="archived-fyi"', 1)[1].split("</summary>", 1)[0]
    assert f'<span id="archived-fyi-n">{n}</span> moved to the archive this week' in line
    assert '<span class="mono">ao inbox --old</span>' in line
    assert line.startswith(" hidden>") is (n == 0)
    assert "7 days after it landed into the archive" in html  # the section's info text


@pytest.mark.unit
def test_fyi_opens_by_time_never_by_its_count():
    js = (UI / "static" / "app.js").read_text()
    assert 'store.get("inboxfyiseen", 0)' not in js and 'store.set("inboxfyiseen"' not in js
    assert "if (!!seen && newest > seen) { fyi.open = true;" in js  # no stored time yet opens nothing
    assert "arch.hidden = !an;" in js and "got.archived_week" in js
