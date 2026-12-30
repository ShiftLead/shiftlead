"""`thread` for an id the person inbox does not hold (design §4.5 screen 6 *An entry no row of the page holds*,
TD-2430): which copy is drawn, a node's mailboxes among those read, and the archive read last and for no id a
mailbox holds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sessionorc.client import AgentError, LocalClient
from sessionorc.mail import PERSON_ARCHIVE_DAYS
from sessionorc.models import PERSON, SYSTEM, MailEntry, Session
from sessionorc.store import PersonArchive


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(mid: str, *, from_: str = "ao-x-w@laptop", to=("ao-x-v@laptop",), **kw) -> MailEntry:
    kw.setdefault("root", mid)
    # stamped now: the tick's sweep ages a week-old note into the archive, and prunes a read one
    return MailEntry(id=mid, from_=from_, to=list(to), at=_now(), kind="note", text=mid, **kw)


def node_record(agent, sid: str, **boxes) -> Session:
    rec = Session(id=sid, name=sid, host="laptop", dir="/tmp/x", adapter="agentshell", kind="interactive")
    for k, v in boxes.items():
        setattr(rec, k, v)
    agent.remote.setdefault("laptop", {})[sid] = rec
    return rec


async def read(mid: str):
    async with LocalClient() as person:
        return await person.call("thread", msg=mid)


async def test_the_copy_is_the_first_addressees_inbox_else_the_senders_outbox(agent):
    both = ["ao-x-v@laptop", "ao-x-u@laptop"]
    node_record(agent, "ao-x-w", outbox=[entry("m-1", to=both)])
    node_record(agent, "ao-x-u", inbox=[entry("m-1", to=both)])  # sorts before the first addressee's id
    v = node_record(agent, "ao-x-v", inbox=[entry("m-1", to=both, read_at=_now())])
    got = await read("m-1")
    assert got["held_by"] == "inbox" and got["to"] == both and got["entry"]["read_at"]  # v's copy, the first named
    v.inbox.clear()
    got = await read("m-1")
    assert got["held_by"] == "inbox" and not got["entry"]["read_at"]
    agent.remote["laptop"]["ao-x-u"].inbox.clear()
    assert (await read("m-1"))["held_by"] == "outbox"


async def test_a_nodes_entries_join_a_person_inbox_entrys_thread(agent):
    agent.person_inbox[:] = [entry("m-2", to=[PERSON])]
    node_record(agent, "ao-x-w", inbox=[entry("m-3", root="m-2", from_=PERSON, to=["ao-x-w@laptop"])])
    got = await read("m-2")
    assert got["held_by"] == "person" and sorted(e["id"] for e in got["entries"]) == ["m-2", "m-3"]


async def test_the_archive_is_read_last_and_for_no_id_a_mailbox_holds(agent, monkeypatch):
    now = datetime.now(UTC)
    old = entry("m-4", from_=SYSTEM, to=[PERSON])
    # as old as a file is sure to be kept: the tick prunes a month that ended longer ago than this (TD-4624)
    agent.person_archive.append([old], "age", now - timedelta(days=PERSON_ARCHIVE_DAYS))
    reads: list[str] = []
    real = PersonArchive.find
    monkeypatch.setattr(PersonArchive, "find", lambda self, mid: reads.append(mid) or real(self, mid))
    node_record(agent, "ao-x-w", inbox=[entry("m-5")])
    assert (await read("m-5"))["held_by"] == "inbox"
    agent.person_inbox[:] = [entry("m-6", to=[PERSON])]
    assert (await read("m-6"))["held_by"] == "person"
    assert reads == []
    got = await read("m-4")
    assert got["held_by"] == "archive" and got["entry"]["archived_at"] and [e["id"] for e in got["entries"]] == ["m-4"]
    with pytest.raises(AgentError, match="nothing holds m-nope"):
        await read("m-nope")
    assert reads == ["m-4", "m-nope"]


def test_find_takes_the_newest_months_last_line(tmp_path):
    arch = PersonArchive(tmp_path)
    e = entry("m-7", to=[PERSON])
    arch.append([e], "age", datetime(2026, 9, 2, tzinfo=UTC))
    arch.append([e], "cap", datetime(2026, 10, 2, tzinfo=UTC))
    arch.append([e], "fold", datetime(2026, 10, 3, tzinfo=UTC))
    assert arch.find("m-7")["why"] == "fold" and arch.find("m-8") is None
