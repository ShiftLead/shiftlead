"""An attempt's host agent (design §4.9b *A build reviewer's fitness*, *How an attempt ends*): the scratch one, its
`stage_end` the judge's own. `judge_agent.py <tmux socket>`, run inside the fence by the running code's Python, so
`sessionorc` and `shiftlead` are that install's."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

STAGES = Path("/j/stages")
OUTCOMES = ("ship", "changes-wanted", "other")


def stage_stub(stages: Path) -> Callable[..., Any]:
    """`rpc_stage_end` for an attempt: a review stage's outcomes, the reason and the counts asked for as the home
    asks them; `stages/<session>.json` takes the accepted end."""

    async def rpc_stage_end(
        self: Any,
        id: str = "",
        outcome: str = "",
        reason: str = "",
        caller: Any = None,
        findings: int | None = None,
        blocking: int | None = None,
        **_: Any,
    ):
        from sessionorc.agent_common import RpcError
        from shiftlead import stage_end

        s = self._find(id)
        if not self._is_self(s, caller):
            raise RpcError("this entry is not yours: a stage is ended by the session that holds it")
        if (stages / f"{s.id}.json").exists():
            raise RpcError("this stage has ended: your verdict is taken")
        if outcome not in OUTCOMES:
            raise RpcError(f"{outcome!r} is not an outcome of a review stage; its outcomes are {', '.join(OUTCOMES)}")
        if outcome != "ship" and not reason.strip():
            raise RpcError(f"`{outcome}` needs --reason")
        try:
            counts = stage_end.counts(outcome, findings, blocking)
        except stage_end.Refused as e:
            raise RpcError(str(e)) from None
        n, m = counts or (0, 0)
        got = {"outcome": outcome, "findings": n, "blocking": m}
        (stages / f"{s.id}.json").write_text(json.dumps(got), encoding="utf-8")
        entry = (s.lane or ["?"])[0]
        return {"entry": entry, "outcome": outcome, "went": "the judge"}

    return rpc_stage_end


def main(argv: list[str]) -> int:
    import look_home

    from sessionorc.agent import HostAgent

    HostAgent.rpc_stage_end = stage_stub(STAGES)
    return look_home.run_agent(argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
