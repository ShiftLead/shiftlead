"""A standing note folds (design §4.10 *The person inbox sheds its own*, rule 2, TD-2593; built by TD-2640): a `system`
note to the person names its fold key, and one that lands while the person inbox holds a `system` FYI of the same key
takes its place under a new id — its count and first time kept, the older one in the archive (`why: fold`)."""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc.client import LocalClient
from sessionorc.models import PERSON, SYSTEM, MailEntry

ROOT = pathlib.Path(__file__).parents[1]
SRC = ROOT / "src"


def iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def system(agent) -> list[MailEntry]:
    return [e for e in agent.person_inbox if e.from_ == SYSTEM]


def fyi_count(agent) -> int:
    return sum(1 for e in agent.person_inbox if not e.open)


async def test_two_refused_notes_for_one_entry_fold_into_one(agent):
    agent._system_note(PERSON, "The home cannot move TD-7 (team t): first reason", team="t", fold="refused:t:TD-7")
    first = system(agent)[-1]
    first.at = iso(datetime.now(UTC) - timedelta(hours=3))  # landed earlier
    first.read_at = iso(datetime.now(UTC))  # read, and still folded (rule 2: whatever has happened to it)
    before = fyi_count(agent)
    agent._system_note(PERSON, "The home cannot move TD-7 (team t): newer reason", team="t", fold="refused:t:TD-7")
    got = [e for e in system(agent) if e.fold == "refused:t:TD-7"]
    assert len(got) == 1
    e = got[0]
    assert e.folds == 2 and e.first_at == first.at and e.text.endswith("newer reason") and e.id != first.id
    assert e.team == "t" and e.subject and "newer reason" in e.subject
    assert fyi_count(agent) == before  # the FYI count does not rise
    archived = agent.person_archive.read(1, datetime.now(UTC))
    assert [(d["id"], d["why"]) for d in archived] == [(first.id, "fold")]
    assert first.id not in [x.id for x in agent.person_store.load()]  # in the same save
    assert agent.person_archive.week(datetime.now(UTC)) == 0  # a fold is not counted in the week's line

    agent._system_note(PERSON, "The home cannot move TD-7 (team t): third", team="t", fold="refused:t:TD-7")
    third = system(agent)[-1]
    assert third.folds == 3 and third.first_at == first.at and len(system(agent)) == 1


async def test_a_note_for_another_entry_does_not_fold(agent):
    agent._system_note(PERSON, "TD-7 stands", team="t", fold="refused:t:TD-7")
    agent._system_note(PERSON, "TD-8 stands", team="t", fold="refused:t:TD-8")
    assert [(e.fold, e.folds) for e in system(agent)] == [("refused:t:TD-7", None), ("refused:t:TD-8", None)]
    assert agent.person_archive.read(1, datetime.now(UTC)) == []


async def test_after_a_dismiss_the_next_note_stands_alone(agent):
    agent._system_note(PERSON, "a flow stopped passing", team="t", fold="flow-check:t")
    agent._system_note(PERSON, "a flow stopped passing again", team="t", fold="flow-check:t")
    assert system(agent)[-1].folds == 2
    async with LocalClient() as person:
        await person.call("inbox_dismiss", msg=[system(agent)[-1].id])
    assert system(agent) == []
    agent._system_note(PERSON, "and once more", team="t", fold="flow-check:t")
    e = system(agent)[-1]
    assert e.folds is None and e.first_at is None and e.fold == "flow-check:t"


async def test_a_one_off_never_folds(agent):
    agent._system_note(PERSON, "merged repo #1 — bump", fold=None)
    agent._system_note(PERSON, "merged repo #1 — bump", fold=None)
    assert [(e.fold, e.folds) for e in system(agent)] == [(None, None), (None, None)]


async def test_a_session_note_and_an_open_question_never_fold(agent):
    now = iso(datetime.now(UTC))
    session = MailEntry(id="m-s", from_="ao-w1", to=[PERSON], at=now, kind="note", text="x")
    session.fold = "k"  # never written so by a send; even so, only a `system` FYI folds
    agent.person_inbox.append(session)
    agent._system_note(PERSON, "the home's", fold="k")
    assert "m-s" in [e.id for e in agent.person_inbox] and system(agent)[-1].folds is None


async def test_a_note_to_the_person_with_no_key_is_refused(agent):
    with pytest.raises(TypeError):
        agent._system_note(PERSON, "no key")
    assert system(agent) == []


async def test_a_fold_whose_archive_fails_files_the_note_unfolded_and_the_next_folds_both(agent):
    agent._system_note(PERSON, "one", fold="tools-version")
    real = agent.person_archive.append

    def broken(*a, **kw):
        raise OSError("disk full")

    agent.person_archive.append = broken
    agent._system_note(PERSON, "two", fold="tools-version")
    assert [e.text for e in system(agent)] == ["one", "two"] and system(agent)[-1].folds is None
    agent.person_archive.append = real
    agent._system_note(PERSON, "three", fold="tools-version")
    assert [(e.text, e.folds) for e in system(agent)] == [("three", 3)]


def test_the_fold_fields_round_trip():
    e = MailEntry(id="m-1", from_=SYSTEM, to=[PERSON], at="2026-12-10T00:00:00Z", kind="note", text="x")
    e.fold, e.folds, e.first_at = "spend:a:day", 4, "2026-12-09T00:00:00Z"
    back = MailEntry.from_dict(e.to_dict())
    assert (back.fold, back.folds, back.first_at) == ("spend:a:day", 4, "2026-12-09T00:00:00Z")
    assert MailEntry.from_dict({"id": "m-2", "from": "x", "to": [], "at": "", "kind": "note", "text": ""}).folds is None


# -- every call site names its key ----------------------------------------------------------------------------------


def _person_calls() -> list[tuple[str, int, ast.Call]]:
    out = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr != "_system_note" or not node.args:
                continue
            first = node.args[0]
            if (isinstance(first, ast.Name) and first.id == "PERSON") or (
                isinstance(first, ast.Constant) and first.value == "person"
            ):
                out.append((str(path.relative_to(ROOT)), node.lineno, node))
    return out


@pytest.mark.unit
def test_every_system_note_to_the_person_names_its_fold_key():
    calls = _person_calls()
    assert len(calls) >= 20, "the walk found the call sites"  # agent_tick alone holds a dozen
    missing = [f"{p}:{n}" for p, n, c in calls if not any(k.arg == "fold" for k in c.keywords)]
    assert missing == [], f"each _system_note(PERSON, …) names fold= (design §4.10 rule 2): {missing}"


@pytest.mark.unit
def test_each_key_the_code_names_is_in_the_designs_list():
    """A key's prefix, as each call names it, is one §4.10 rule 2 lists (*a `system` note added later names its key,
    or `None`, beside its call, and this list names it*)."""
    design = (ROOT / "docs" / "design" / "4.10-messages.md").read_text(encoding="utf-8")
    rule = design.split("2. **A standing note folds**", 1)[1].split("3. **An FYI ages into the archive**", 1)[0]
    prefixes = set()
    for _p, _n, c in _person_calls():
        k = next(k.value for k in c.keywords if k.arg == "fold")
        if isinstance(k, ast.JoinedStr):
            head = k.values[0]
            prefixes.add(head.value if isinstance(head, ast.Constant) else "")
        elif isinstance(k, ast.Constant) and isinstance(k.value, str):
            prefixes.add(k.value)
    promote = (SRC / "sessionorc" / "promote.py").read_text(encoding="utf-8")
    assert 'f"promote:{repo}"' in promote and 'f"promote-stale:{repo}"' in promote
    assert "f\"promote-{'branch' if t == branch_note(repo) else 'tag'}:{repo}\"" in promote
    prefixes |= {"promote:", "promote-branch:", "promote-tag:", "promote-stale:"}  # promote.survey's pairs
    prefixes.discard("")
    for pre in sorted(prefixes):
        assert f"`{pre}" in rule, f"{pre} is named in §4.10 rule 2's list of keys"


# -- the row and the CLI ---------------------------------------------------------------------------------------------


@pytest.mark.unit
def test_the_row_and_ao_inbox_say_how_many_times_since_when():
    from shiftlead import cli
    from shiftlead.ui.common import folded

    first = iso(datetime.now(UTC) - timedelta(hours=2, minutes=5))
    e = {"folds": 3, "first_at": first}
    assert folded(e) == 3 and folded({"folds": 1}) == 0 and folded({}) == 0 and folded({"folds": True}) == 0
    assert cli._folds(e) == " · 3 times since 2h" and cli._folds({"folds": None}) == ""


@pytest.mark.unit
def test_the_inbox_row_draws_the_fold_after_its_age(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    (tmp_path / "hosts.yml").write_text("local:\n  name: kmaster\n  local: true\n")
    from shiftlead.ui.app import templates

    first = iso(datetime.now(UTC) - timedelta(hours=2, minutes=5))
    row = {
        "id": "m-f", "from": "system", "from_name": "system", "from_role": "system", "to": [PERSON],
        "at": iso(datetime.now(UTC)), "kind": "note", "text": "The home cannot move TD-7.", "subject": "x",
        "folds": 3, "first_at": first, "fold": "refused:t:TD-7",
    }  # fmt: skip
    macro = templates.env.get_template("inbox_row.html").make_module({"origin": "", "mode": None})
    html = str(macro.head(row))
    age = html.split('class="st age"', 1)[1]
    assert "· 3 times since" in age and f'data-since="{first}">2h 5m</span>' in age
    assert "times since" not in str(macro.head({**row, "folds": None}))
