"""Which answers carry the readings' counts (design §4.4 *The rows a page draws*, TD-3217): a call whose write moved a
count, done, refused or failed, and never a read — the `settings`, `host` and `inbox` reads a page makes on every
`GET` among them, which are not in `identity.READS` — so a page's read never names counts to wait for. A call of the
person's that moved the person inbox derives the Queue in its own call, so its re-read waits on no tick. Each is read
through the socket, as the UI's `LocalClient` reads the real host agent's reply."""

from __future__ import annotations

from datetime import UTC, datetime

from conftest import park_ticks
from test_queue import _entry, _repo, archives

from sessionorc import client as client_mod
from sessionorc import identity
from sessionorc.client import LocalClient
from sessionorc.models import PERSON, SYSTEM


async def _home(agent, tmp_path):
    await park_ticks(agent)  # no tick moves a count under the test: only the calls do
    root, r = _repo(tmp_path, "r", [_entry(1, "x", Priority="Low")])
    agent._repos = {root: r}
    agent._archived = archives(agent._repos)
    await agent._queue_pass(datetime.now(UTC))
    return root


async def _boxed(person: LocalClient, method: str, **params) -> tuple[dict, dict]:
    box: dict = {}
    token = client_mod.counts_box.set(box)
    try:
        got = await person.call(method, **params)
    finally:
        client_mod.counts_box.reset(token)
    return got, box


async def test_a_pages_reads_answer_no_counts(agent, tmp_path):
    await _home(agent, tmp_path)
    reads = ("settings", "host", "inbox")
    assert not set(reads) & identity.READS  # the reads the review found answered with counts (#6061)
    async with LocalClient() as person:
        for method in reads:
            _, box = await _boxed(person, method)
            assert "counts" not in box, f"a {method} read named counts to wait for"


async def test_a_dismiss_answers_counts_its_queue_is_already_at(agent, tmp_path):
    """The dismiss moves the person inbox's `rev`; its answer carries the counts after it, and the `queue` reading,
    derived again in the dismiss's own call, names that `rev` — so a re-read naming them waits for no tick."""
    await _home(agent, tmp_path)
    agent._system_note(PERSON, "a flow stopped passing", team="t", fold="flow-check:t")
    note = next(e for e in agent.person_inbox if e.from_ == SYSTEM)
    rev = agent.person_store.rev
    async with LocalClient() as person:
        _, box = await _boxed(person, "inbox_dismiss", msg=[note.id])
        counts = box["counts"]
        assert counts["rev"] > rev and counts["rev"] == agent.person_store.rev
        queue = await person.call("queue")
    assert queue["counts"]["rev"] == counts["rev"], "the Queue's reading waits on the next tick for the dismiss"


async def test_a_refused_write_that_moved_nothing_answers_no_counts(agent, tmp_path):
    await _home(agent, tmp_path)
    async with LocalClient() as person:
        _, box = await _boxed(person, "inbox_dismiss", msg=["m-none"])
    assert "counts" not in box
