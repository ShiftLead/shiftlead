"""The homes' half of the host agent (design §4.4c, `sessionorc.agent_homes`), for a stub that mixes in only the
mixin it tests: one home alone, whose branch is read by `tests/test_homes.py`."""

from __future__ import annotations

from shiftlead.statebranch import Elsewhere


class NoHomes:
    def _homes_id(self) -> str:
        return "aaaaaaaa"

    def _homes_tasks(self, roots, passed) -> None:
        pass

    async def _homes_step(self, root):
        return None

    def _homes_held_now(self, repo):
        return None

    async def _homes_held_why(self, repo):
        return None

    def _homes_predicate(self, repo):
        return None, ""

    def _homes_elsewhere(self, repo):
        return Elsewhere()

    async def _homes_start(self, team, repo, *, person=False) -> None:
        pass

    async def _schedule_homes(self, team, repo):
        return None

    def _homes_page(self, team, repo, started=False):
        return True, None

    async def _homes_whose(self, team, repo):
        return {"kind": "mine", "name": ""}

    async def _homes_delete(self, team, repo) -> None:
        pass

    async def _team_mine(self, name, doc) -> bool:
        return True
