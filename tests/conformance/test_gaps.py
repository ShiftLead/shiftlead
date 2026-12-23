"""What an adapter leaves out says why (design §4.3, TD-3522): the three lists cover the contract block, and every
registered agent adapter gives each offer or names why not. It reads the ledger, so it is among the tests a
documents-only pull request runs (`pdm run test-docs`): archiving an entry can break it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from _harness import FIXTURES, HARNESSES, agent_adapters, gap_problems, manifest
from design_doc import section

from sessionorc import adapters
from sessionorc.adapters import FACT_MEMBERS, OFFER_MEMBERS, OFFER_NAMES, REQUIRED_MEMBERS, Gap
from sessionorc.screen import Match

pytestmark = pytest.mark.unit

LISTS = (REQUIRED_MEMBERS, FACT_MEMBERS, OFFER_MEMBERS)


def _block_members() -> set[str]:
    m = re.search(r"```python\nclass Adapter\(Protocol\):\n(.*?)\n```", section("4.3"), re.S)
    assert m, "§4.3 has no `class Adapter(Protocol)` block"
    return set(re.findall(r"^    def (\w+)\(", m.group(1), re.M) + re.findall(r"^    (\w+): ", m.group(1), re.M))


def misplaced(members: set[str], lists: tuple[tuple[str, ...], ...] = LISTS) -> dict[str, int]:
    """The members in none of the lists or in more than one, with how many; and a list's name that is no member."""
    held = [n for names in lists for n in names]
    return {n: held.count(n) for n in members | set(held) if n not in members or held.count(n) != 1}


def test_every_member_of_the_contract_block_is_in_exactly_one_list():
    members = _block_members()
    assert {"launch", "usage_for", "gaps", "permission_channel"} <= members, "the block was not read"
    assert misplaced(members) == {}


def test_a_member_in_no_list_or_in_two_fails():
    assert misplaced({"a", "b"}, (("a",), (), ())) == {"b": 0}
    assert misplaced({"a"}, (("a",), ("a",), ())) == {"a": 2}
    assert misplaced({"a"}, (("a", "gone"), (), ())) == {"gone": 1}


@pytest.mark.parametrize("name", agent_adapters())
def test_every_offer_works_or_says_why_not(name, tmp_path, monkeypatch):
    # an offer may be read from what is installed (Gemini's start_context_system, from the machine layer, TD-3752),
    # so each is read under the harness's scratch layer, never this machine's
    HARNESSES[name].stub_setup(tmp_path, monkeypatch)
    got = gap_problems(
        adapters.get(name),
        shipped=manifest(name),
        fixtures=FIXTURES / name,
        harness=HARNESSES[name],
        tmp=tmp_path,
        mp=monkeypatch,
    )
    assert got == [], "\n".join(got)


# -- made-up adapters --------------------------------------------------------------------------------


def _reading(profile: str) -> dict:
    return {"reason": "ok", "windows": [{"label": "5h", "pct": 3, "resets": None}]}


class MadeUp:
    """An agent adapter that gives every offer, its usage read from nothing and its limit off a screen's words."""

    name = "made-up"
    implements = frozenset(adapters.OPTIONAL_METHODS)
    permission_channel = marks_errors = start_context = start_context_system = True
    instructions_file = "MADE.md"
    gaps: dict[str, Gap] = {}

    def __init__(self, **changes: object):
        for offer in OFFER_NAMES:
            if offer not in ("usage", "limited") and offer not in vars(MadeUp):
                setattr(self, offer, lambda *a, **k: None)
        self.usage_for = _reading
        self.explain = lambda tail: (
            Match(rule="r", state="limited", evidence=tail) if any("limit" in r for r in tail) else None
        )
        for k, v in changes.items():
            setattr(self, k, v)

    def classify(self, pane: object, tail: list[str]) -> None:
        return None


class MadeUpHarness:
    def usage(self, tmp_path: Path, monkeypatch: object, reply: Path) -> str:
        return "p"


def _ledger(tmp_path: Path) -> Path:
    """A ledger with TD-1 open and TD-2 archived."""
    d = tmp_path / "ledger"
    (d / "archive").mkdir(parents=True)
    (d / "TD-1.md").write_text("", encoding="utf-8")
    (d / "archive" / "TD-2.md").write_text("", encoding="utf-8")
    return d


def _check(tmp_path: Path, monkeypatch, ad: object, *, usage=True, limit=None) -> list[str]:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir(exist_ok=True)
    (fixtures / "reply.json").write_text("{}", encoding="utf-8")
    (fixtures / "capped.txt").write_text("you hit your limit\n", encoding="utf-8")
    (fixtures / "busy.txt").write_text("the server is overloaded\n", encoding="utf-8")
    (fixtures / "same.txt").write_text("limit: try later\n", encoding="utf-8")
    shipped = {**({"usage": ["reply.json"]} if usage else {}), **({"limit": limit} if limit else {})}
    return gap_problems(
        ad,
        shipped=shipped,
        fixtures=fixtures,
        harness=MadeUpHarness(),
        tmp=tmp_path / "run",
        mp=monkeypatch,
        ledger=_ledger(tmp_path),
    )


def _one(got: list[str], *words: str) -> None:
    assert len(got) == 1, got
    assert got[0].startswith("made-up: ") and all(w in got[0] for w in words), got


def test_an_adapter_that_gives_everything_passes_and_a_working_usage_needs_no_limit_fixture(tmp_path, monkeypatch):
    assert _check(tmp_path, monkeypatch, MadeUp()) == []


def test_an_offer_neither_working_nor_in_gaps_fails_naming_the_three_answers(tmp_path, monkeypatch):
    got = _check(tmp_path, monkeypatch, MadeUp(model_in_use=None))
    _one(got, "model_in_use", "`entry`", "`never`", "`without`")


@pytest.mark.parametrize(
    "offer, changes",
    [
        ("permission_channel", {"permission_channel": False}),
        ("mail", {"implements": frozenset(adapters.OPTIONAL_METHODS) - {"mail"}}),
    ],
)
def test_a_false_bool_and_an_undeclared_method_do_not_work(tmp_path, monkeypatch, offer, changes):
    _one(_check(tmp_path, monkeypatch, MadeUp(**changes)), offer, "neither")


def test_an_offer_that_works_and_is_in_gaps_fails(tmp_path, monkeypatch):
    got = _check(tmp_path, monkeypatch, MadeUp(gaps={"model_in_use": Gap(entry="TD-1")}))
    _one(got, "model_in_use", "works and is in gaps")


@pytest.mark.parametrize(
    "value, words",
    [
        (None, ("unset the core reads it as on",)),
        (True, ("works and is in gaps",)),
    ],
)
def test_a_permission_channel_gap_needs_it_set_false(tmp_path, monkeypatch, value, words):
    class Unset(MadeUp):
        pass

    ad = Unset(gaps={"permission_channel": Gap(never="no hook answers")})
    monkeypatch.delattr(MadeUp, "permission_channel")
    if value is not None:
        ad.permission_channel = value
    _one(_check(tmp_path, monkeypatch, ad), "permission_channel", *words)


def test_a_gap_for_no_offer_fails(tmp_path, monkeypatch):
    _one(_check(tmp_path, monkeypatch, MadeUp(gaps={"usage_for": Gap(never="x")})), "usage_for", "no offer")


@pytest.mark.parametrize(
    "gap, words",
    [
        (Gap(), ("gives 0",)),
        (Gap(entry="TD-1", never="x"), ("gives 2",)),
        (Gap(entry="TD-2"), ("TD-2", "archived")),
        (Gap(entry="TD-9"), ("TD-9", "does not exist")),
        (Gap(without="TD-9"), ("TD-9", "does not exist")),
        (Gap(without="the person said so"), ("no ledger entry",)),
    ],
)
def test_a_gap_whose_answer_is_not_one_fails(tmp_path, monkeypatch, gap, words):
    _one(_check(tmp_path, monkeypatch, MadeUp(model_in_use=None, gaps={"model_in_use": gap})), "model_in_use", *words)


@pytest.mark.parametrize("gap", [Gap(entry="TD-1"), Gap(never="it cannot"), Gap(without="TD-2"), Gap(without="TD-1")])
def test_each_of_the_three_answers_passes(tmp_path, monkeypatch, gap):
    assert _check(tmp_path, monkeypatch, MadeUp(model_in_use=None, gaps={"model_in_use": gap})) == []


CAPPED, BUSY = {"pane": "capped.txt"}, {"pane": "busy.txt"}
BOTH = {"capped": CAPPED, "busy": BUSY}


@pytest.mark.parametrize("usage_for", [None, lambda p: None, lambda p: {"reason": "error"}])
def test_an_absent_usage_reading_or_one_that_never_answers_is_a_gap(tmp_path, monkeypatch, usage_for):
    got = _check(tmp_path, monkeypatch, MadeUp(usage_for=usage_for), limit=BOTH)
    _one(got, "usage neither works")


def test_a_usage_reading_with_no_captured_reply_is_a_gap(tmp_path, monkeypatch):
    _one(_check(tmp_path, monkeypatch, MadeUp(), usage=False, limit=BOTH), "usage neither works", "captured")


def _no_usage(**changes: object) -> MadeUp:
    return MadeUp(usage_for=None, gaps={"usage": Gap(never="no source")}, **changes)


def test_without_a_usage_reading_limited_works_on_a_capped_and_a_busy_fixture(tmp_path, monkeypatch):
    assert _check(tmp_path, monkeypatch, _no_usage(), limit=BOTH) == []


@pytest.mark.parametrize(
    "limit, words",
    [
        ({"capped": CAPPED, "busy": {"pane": "same.txt"}}, ("`busy` reads `limited` too",)),
        ({"capped": CAPPED}, ("no captured busy",)),
        (None, ("no captured capped and busy",)),
        ({"capped": BUSY, "busy": BUSY}, ("`capped` does not read",)),
    ],
)
def test_without_a_usage_reading_limited_needs_both_fixtures_to_read_apart(tmp_path, monkeypatch, limit, words):
    _one(_check(tmp_path, monkeypatch, _no_usage(), limit=limit), "limited neither works", *words)


def test_a_hook_payload_is_a_limit_fixture_too(tmp_path, monkeypatch):
    from shiftlead.adapters.claude_code.hook import translate

    class Harness(MadeUpHarness):
        def hook_params(self, payload, *, at_composer):
            return translate(payload, at_composer=at_composer)

    lines = [{"hook_event_name": "StopFailure", "error": e} for e in ("rate_limit", "overloaded_error")]
    (tmp_path / "h.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    spec = {"capped": {"hooks": "h.jsonl"}, "busy": {"hooks": "h.jsonl", "line": 1}}
    got = gap_problems(
        _no_usage(),
        shipped={"limit": spec},
        fixtures=tmp_path,
        harness=Harness(),
        tmp=tmp_path / "run",
        mp=monkeypatch,
        ledger=_ledger(tmp_path),
    )
    assert got == []
