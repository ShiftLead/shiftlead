"""TD-274: the `host` reading's `waiting`, and the stand-in home its neighbours' tests share."""

from __future__ import annotations

from sessionorc.models import PERSON, SYSTEM, MailEntry, Session, now_iso

CLEAN = {"branch": "w", "dirty": 0, "unpushed": 0}
MANAGER = "ao-t-manager"
START = "2026-09-28T06:00:00Z"


def _rec(name: str, **kw) -> Session:
    base = dict(
        id=f"ao-t-{name}", name=name, kind="interactive", adapter="shell", dir="/tmp/x", state="idle",
        team="g", unattended=True, supervised=True, git=dict(CLEAN), controllers=[MANAGER], created=START,
        out_of_work={"at": "2026-09-28T06:56:00Z", "why": f"{name} found nothing pickable"},
    )  # fmt: skip
    return Session(**{**base, **kw})


def _manager(**kw) -> Session:
    return _rec("manager", capabilities=["control"], controllers=[], out_of_work=None, **kw)


class _Home:
    """The agent's close and its policy send stood in for: what the tick closed and typed, in order."""

    def __init__(self, agent, monkeypatch, *recs: Session) -> None:
        self.agent, self.closed, self.sent, self.takes, self.closers = agent, [], [], True, []
        for r in recs:
            r.host = agent.host
            agent.sessions[r.id] = r
        monkeypatch.setattr(agent, "rpc_close", self._close)
        monkeypatch.setattr(agent, "_policy_send", self._send)

    async def _close(self, id: str, closer: dict | None = None, reap: bool | str = True) -> dict:
        s = self.agent.sessions[id]
        self.closers.append(closer)
        s.set_state("closed", confidence="scraped")
        s.closed_at, s.closed_for = now_iso(), None
        self.closed.append(s.name)
        return {}

    async def _send(self, s: Session, text: str) -> bool:
        if self.takes:
            self.sent.append((s.name, text))
        return self.takes

    def notes(self) -> list[str]:
        return [e.text for e in self.agent.person_inbox if e.from_ == SYSTEM]


async def test_the_host_reading_carries_what_each_session_waits_on(agent):
    """TD-274's client half: nobody but a person reads the person inbox, so the home's `host`
    reading carries `waiting` — the reference and the bound, never the text — for the page's
    *concluded* and a session's `ao team status`."""
    agent.person_inbox.append(
        MailEntry(id="m-h", from_="ao-x-g1", to=[PERSON], at=START, kind="steer", text="secret?", about="td-7",
                  bound="2026-10-02T09:57:00Z", default="d")
    )  # fmt: skip
    got = (await agent.rpc_host())["waiting"]
    assert got == {"ao-x-g1": [{"id": "m-h", "ref": "TD-007", "bound": "2026-10-02T09:57:00Z"}]}
    assert "secret" not in str(got)
