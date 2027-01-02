"""The mail's part of a PR's read (design §4.9b *The reader*, TD-093): `pr` on an `ask`, the reply's verdict and
`prs_waiting` on the view. No record holds a reader (TD-4753, `test_no_reader.py`)."""

from __future__ import annotations

import pytest

from sessionorc import reports
from sessionorc.client import AgentError, LocalClient


def _own(tmp_path, name: str) -> str:
    """A directory of its own: a stand-in for an agent keeps the anchor rule (§9 invariant 2)."""
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    return str(d)


async def test_pr_rides_an_ask(agent, tmp_path):
    async with LocalClient() as person:

        async def mk(n: str, **kw):
            params = {"name": n, "dir": _own(tmp_path, n), "adapter": "agentshell", "argv": ["bash", "--norc"], **kw}
            return (await person.call("create", **params))["id"]

        w = await mk("w", team="t", unattended=True)
        tl = await mk("tl", team="t", unattended=True)
        assert (await person.call("get", id=tl))["prs_waiting"] is None
        async with LocalClient(caller=w) as wc:
            with pytest.raises(AgentError, match="only on an `ask`"):
                await wc.call("msg", to=tl, text="#12 is green", kind="note", pr=12)
            with pytest.raises(AgentError, match="positive integer"):
                await wc.call("msg", to=tl, text="#12 is green", kind="ask", pr="12")
            q = (await wc.call("msg", to=tl, text="#12: the doorbell, green, reviewed", kind="ask", pr=12))["entry"]
            await wc.call("msg", to=tl, text="rebase or merge?", kind="ask")  # a question, not a PR
        assert q["pr"] == 12
        seen = await person.call("get", id=tl)
        assert seen["asks_waiting"] == 2 and seen["prs_waiting"] == {
            "n": 1,
            "oldest": q["at"],
            "asks": [{"from": w, "pr": 12}],
        }
        # each ask's sender and PR, in the order they came, and never the text (TD-333): what a switch
        # of flow leaves with this reader (§4.9c)
        w2 = await mk("w2", team="t", unattended=True)
        async with LocalClient(caller=w2) as w2c:
            q2 = (await w2c.call("msg", to=tl, text="#13: green", kind="ask", pr=13))["entry"]
        seen = await person.call("get", id=tl)
        assert seen["prs_waiting"] == {
            "n": 2,
            "oldest": q["at"],
            "asks": [{"from": w, "pr": 12}, {"from": w2, "pr": 13}],
        }
        async with LocalClient(caller=tl) as tc:
            # a reader's reply to a PR's ask says what it came to (§4.9c, TD-315): refused without a verdict
            with pytest.raises(AgentError, match="--verdict pass | merged | findings"):
                await tc.call("msg", reply_to=q["id"], kind="reply", text="merged #12")
            with pytest.raises(AgentError, match="a verdict is one of"):
                await tc.call("msg", reply_to=q["id"], kind="reply", text="merged #12", verdict="lgtm")
            got = (await tc.call("msg", reply_to=q["id"], kind="reply", text="merged #12", verdict="merged"))["entry"]
            assert got["verdict"] == "merged"
            await tc.call("msg", reply_to=q2["id"], kind="reply", text="merged #13", verdict="merged")
        assert (await person.call("get", id=tl))["prs_waiting"] is None


@pytest.mark.integration
async def test_a_second_ask_is_a_reply_to_the_readers_findings_and_the_queue_holds_one(agent, tmp_path):
    """TD-251, design §4.9b *The reader*: findings come back on the thread, and the author asks again
    as a **reply to them** — `--thread` names a question put to the person and is refused toward a
    reader. The second ask's root is the first's, and the seat's queue shows the PR once."""
    async with LocalClient() as person:

        async def mk(n: str, **kw):
            params = {"name": n, "dir": _own(tmp_path, n), "adapter": "agentshell", "argv": ["bash", "--norc"], **kw}
            return (await person.call("create", **params))["id"]

        w = await mk("w", team="t", unattended=True)
        tl = await mk("tl", team="t", unattended=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            first = (await wc.call("msg", to=tl, text="#12: green, reviewed", kind="ask", pr=12))["entry"]
            found = (
                await tc.call(
                    "msg", reply_to=first["id"], kind="reply", text="the mark is read twice", verdict="findings"
                )
            )["entry"]
            assert (await person.call("get", id=tl))["prs_waiting"] is None, "answered: the PR is the author's"
            with pytest.raises(AgentError, match="name `person` as the addressee"):
                await wc.call("msg", to=tl, text="#12: fixed", kind="ask", pr=12, thread=first["id"])
            again = (await wc.call("msg", reply_to=found["id"], text="#12: fixed", kind="ask", pr=12))["entry"]
            assert again["root"] == first["id"] and again["pr"] == 12 and again["to"] == [tl]
            assert (await person.call("get", id=tl))["prs_waiting"] == {
                "n": 1,
                "oldest": again["at"],
                "asks": [{"from": w, "pr": 12}],
            }
            await tc.call("msg", reply_to=again["id"], kind="reply", text="merged #12", verdict="merged")
        assert (await person.call("get", id=tl))["prs_waiting"] is None
        for sid in (w, tl):
            await person.call("kill", id=sid)


@pytest.mark.integration
async def test_a_verdict_rides_only_on_a_reply_to_a_prs_ask_and_the_person_needs_none(agent, tmp_path):
    """§4.9c *What this replaces*, the first shape's "The reader's answer carries a verdict" (TD-315 slice 1):
    `--verdict` on any other message
    is refused, and the person's word on a PR's ask — past its bound it is theirs — needs none."""
    async with LocalClient() as person:

        async def mk(n: str, **kw):
            params = {"name": n, "dir": _own(tmp_path, n), "adapter": "agentshell", "argv": ["bash", "--norc"], **kw}
            return (await person.call("create", **params))["id"]

        w = await mk("w", team="t", unattended=True)
        tl = await mk("tl", team="t", unattended=True)
        async with LocalClient(caller=w) as wc, LocalClient(caller=tl) as tc:
            with pytest.raises(AgentError, match="a verdict rides only on a reply"):
                await wc.call("msg", to=tl, text="#12 is green", kind="ask", pr=12, verdict="pass")
            plain = (await wc.call("msg", to=tl, text="rebase or merge?", kind="ask"))["entry"]
            with pytest.raises(AgentError, match="a verdict rides only on a reply"):
                await tc.call("msg", reply_to=plain["id"], kind="reply", text="rebase", verdict="pass")
            got = (await tc.call("msg", reply_to=plain["id"], kind="reply", text="rebase"))["entry"]
            assert got["verdict"] is None, "a question that is no PR's is answered as before"
            asked = await wc.call("msg", to="person", text="#14: the reader did not answer", kind="ask", pr=14)
        said = (await person.call("msg", reply_to=asked["entry"]["id"], kind="reply", text="merge it"))["entry"]
        assert said["verdict"] is None, "the person's word ends it: a word, not a verdict"
        for sid in (w, tl):
            await person.call("kill", id=sid)


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    """An `ask` carrying `pr` reads the PR's checks (TD-658): never a real `gh` here."""
    monkeypatch.setattr(reports, "pr_view", lambda root, pr, timeout=30.0: "no gh in tests")
