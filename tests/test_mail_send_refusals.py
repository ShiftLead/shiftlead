"""The refusals and forwarding cases of one send (design §4.10) that no other test ran: written before `_msg` was cut
into its steps (TD-3711), so each step's words are held where the step now lives."""

import pytest

from sessionorc import mail
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON

pytestmark = pytest.mark.integration


async def _mk(person, tmp_path, name: str) -> str:
    d = tmp_path / name
    d.mkdir()
    made = await person.call("create", name=name, dir=str(d), adapter="agentshell", argv=["bash"], unattended=True)
    return made["id"]


async def test_a_send_that_is_wrong_by_itself_is_refused(agent, tmp_path):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
        async with LocalClient(caller=w) as c:
            for params, words in (
                ({"to": "person", "text": "x", "kind": "shout"}, "unknown message kind 'shout'"),
                ({"to": "person", "text": "x", "form": 0}, "a form is pressed on a reply"),
                ({"to": "person", "text": "   "}, "a message needs a body"),
                ({"to": "person", "text": "x", "source": 3}, "a source is one line of text"),
                ({"to": "person", "text": "x", "outcome": "done", "for_": "m-1", "kind": "ask"}, "not a ask"),
                ({"to": w, "text": "x", "outcome": "done", "for_": "m-1"}, "reported to the person who answered"),
                ({"to": "ao-nobody", "text": "x"}, "no session ao-nobody"),
            ):
                with pytest.raises(AgentError, match=words):
                    await c.call("msg", **params)
        for sid in (w,):
            await person.call("kill", id=sid)


async def test_a_reply_refused_for_what_it_replies_to(agent, tmp_path):
    """A person naming no addressee on their own message; a form's head that takes the text past the cap."""
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
        own = (await person.call("msg", to=w, text="do the thing"))["entry"]["id"]
        with pytest.raises(AgentError, match="is a person's own message: name the addressee"):
            await person.call("msg", text="and this", kind="reply", reply_to=own)
        async with LocalClient(caller=w) as c:
            asked = (await c.call("msg", to="person", text="end?", kind="ask", answers=["Go", "Hold: <note>"]))["entry"]
        with pytest.raises(AgentError, match="once the form's head is put back"):
            await person.call("msg", kind="reply", reply_to=asked["id"], text="x" * (mail.TEXT_CAP - 1), form=1)
        await person.call("kill", id=w)


async def test_the_outcomes_lift_and_reply_is_the_persons_plain_reply_alone(agent, tmp_path):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
        async with LocalClient(caller=w) as c:
            asked = (await c.call("msg", to="person", text="which?", kind="ask"))["entry"]["id"]
        with pytest.raises(RpcError, match="the person's plain reply to its question alone"):
            await agent._msg(
                PERSON, "x", None, "note", None, asked, None, None, lift_first={"root": asked, "id": "TD-1"}
            )
        await person.call("kill", id=w)


async def test_forwarding_ends_on_a_cycle_and_delivers_one_copy_a_record(agent, tmp_path):
    async with LocalClient() as person:
        old, new = await _mk(person, tmp_path, "old"), await _mk(person, tmp_path, "new")
        a, b = agent.sessions[old], agent.sessions[new]
        a.state, a.superseded_by = "closed", new
        got = await person.call("msg", to=[old, new], text="one record, named twice")
        assert got["delivered"] == [new] and got["forwarded"] == {old: new}
        b.state, b.superseded_by = "closed", old  # a cycle: the walk stops where it has been
        got = await person.call("msg", to=old, text="round")
        assert got["delivered"] == [old] and got["forwarded"] == {}  # round to the id written, and no further
