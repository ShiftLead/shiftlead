"""`ao stage end` from the explainer's session (design §4.9i *The session*, §4.7, TD-4167).

The session holds `explain:TD-<n>`, never the entry, and ends `explained` with its file, which `stage_question` checks,
or `other` with a reason, which leaves the question as it is and is told to nobody. Neither opens a pull request or
enters a stage of a flow: the words go on the question's job record. Where the question changed or closed meanwhile the
end is taken and the words are thrown away.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sessionorc import board, entryid, gitinfo, ledger, ledgerboard
from shiftlead import flow3, stage_job, stage_question
from shiftlead.stage_end import Refused
from shiftlead.stage_job_start import EXPLAIN_PREFIX
from shiftlead.stagerecord import StageStore, _now

EXPLAINED = "explained"
THROWN = "the question changed or closed meanwhile: the words are thrown away"


def is_ref(ref: str) -> bool:
    return ref.startswith(EXPLAIN_PREFIX) and entryid.is_id(ref.removeprefix(EXPLAIN_PREFIX))


def _entry_text(root: str, tid: str) -> str | None:
    """The entry's file at the default branch's head, as the home's checkout last fetched it; None where the tree holds
    none, its question gone with it. A git that cannot answer is a refusal to try again."""
    ref = f"refs/remotes/origin/{board.default_branch(Path(root))}"
    path = f"{Path(ledger.ledger_path(Path(root))).as_posix().rstrip('/')}/{tid}.md"

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [*gitinfo.GIT, "-C", root, *args], capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            raise Refused(f"{tid} could not be read at the default branch: try again") from None

    listed = git("ls-tree", ref, "--", path)
    if listed.returncode != 0:
        raise Refused(f"{tid} could not be read at the default branch: try again")
    if not listed.stdout.strip():
        return None
    got = git("show", f"{ref}:{path}")
    if got.returncode != 0:
        raise Refused(f"{tid} could not be read at the default branch: try again")
    return got.stdout


def current_digest(store: StageStore, root: str, tid: str) -> str | None:
    """The digest of the question `tid` asks now: the stage record's intent, or its landed question the default branch
    does not show yet, else the entry's Ask and Answers while its gate holds no answer. None: it asks none."""
    record = store.entry(tid) or {}
    if intent := record.get("intent"):
        return board.mark_digest(str(intent.get("nonce")))
    text = _entry_text(root, tid)
    if text is None:
        return None
    asked = record.get("asked") if record.get("waits") == "person" else None
    if asked and str(asked.get("nonce")) not in text:
        return board.mark_digest(str(asked.get("nonce")))
    read = ledgerboard.entries(text)
    if not read:
        return None
    gates = ledgerboard.parse_gates(read[0]["blocked_raw"], moved=True)
    if ledger.PERSON_OWNER not in [str(w).lower() for w in gates["decisions"]]:
        return None
    if ledgerboard.answer_standing(text, f"decision ({ledger.PERSON_OWNER})", None) is not None:
        return None
    return board.entry_digest(text)


def _give_up(store: StageStore, record: Mapping[str, Any], caller: str, reason: str, closed: bool) -> str:
    """`other`: the question's digest is given up on, with no notice, and the question is left as it is."""
    if not reason.strip():
        raise Refused("`other` needs `--reason`")
    if not closed:
        row = {"outcome": flow3.OTHER, "by": caller, "reason": reason.strip(), "at": _now()}
        new = {**record, "holder": None, "given_up": record.get("question")}
        new["history"] = [*(record.get("history") or []), row]
        store.put_job(new, "other: the question is left as it is", again=True)
    return "the question is left as it is"


def end(
    store: StageStore,
    root: str,
    ref: str,
    caller: str,
    outcome: str,
    reason: str,
    explanation: str | None,
) -> dict[str, Any]:
    """The end's check and its write, under the store's lock as the caller holds it: a refusal writes nothing."""
    tid = ref.removeprefix(EXPLAIN_PREFIX)
    key = stage_job.key_of(stage_job.EXPLAINER, tid)
    record = store.job(key)
    if record is None:
        raise Refused(f"{ref} has no record: this session explains nothing")
    if outcome not in (EXPLAINED, flow3.OTHER):
        raise Refused(f"the explainer ends `{EXPLAINED}` or `{flow3.OTHER}`, not `{outcome}`")
    closed = bool(record.get("closed_at"))
    mine = record.get("holder") == caller or (closed and record.get("closed_holder") == caller)
    if not mine:  # a live lease is not enough: the record may have started again for words this session never read
        raise Refused(f"{ref} is no longer this session's: its question moved on, so end your turn")
    reply = {"entry": ref, "outcome": outcome}
    if outcome == flow3.OTHER:
        return {**reply, "went": _give_up(store, record, caller, reason, closed)}
    if explanation is None:
        raise Refused(f"`{EXPLAINED}` needs `--explanation <file>`")
    answers = list((record.get("asked") or {}).get("answers") or ())
    words, problems = stage_question.read_explanation(explanation, answers)
    if words is None:
        raise Refused(stage_question.refused_explanation(problems))
    if closed or current_digest(store, root, tid) != record.get("question"):
        if not closed:
            store.put_job({**record, "holder": None}, "explained words of an older question", again=True)
        return {**reply, "went": THROWN}
    new = {**record, "holder": None, "words": words, "explained": record.get("explained") or _now()}
    store.put_job(new, "explained", again=True)
    return {**reply, "went": "the words are on the question"}
