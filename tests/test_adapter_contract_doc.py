"""Design §4.3's `class Adapter(Protocol)` block is held to the code (TD-2475).

The block is what an adapter's author builds from, so every member it declares must exist: a method on the
`Adapter` protocol or on one of the shipped adapters, with the parameters the block writes — their names, kinds,
defaults and annotations, and the return annotation — matched exactly by at least one of them (adapters differ
where the block says so); an attribute on at least one of them."""

from __future__ import annotations

import ast
import inspect
import re
from typing import Protocol

import pytest
from design_doc import section

from sessionorc import adapters
from shiftlead.adapters.claude_code import ClaudeCodeAdapter
from shiftlead.adapters.gemini import GeminiAdapter
from shiftlead.adapters.grok import GrokAdapter

CLASSES = (
    adapters.Adapter,
    ClaudeCodeAdapter,
    GeminiAdapter,
    GrokAdapter,
    adapters.ShellAdapter,
    adapters.CommandAdapter,
)


def _block() -> str:
    """The block's code, each line's comment removed."""
    text = section("4.3")
    m = re.search(r"```python\nclass Adapter\(Protocol\):\n(.*?)\n```", text, re.S)
    assert m, "§4.3 has no `class Adapter(Protocol)` block"
    return "\n".join(line.split("#", 1)[0].rstrip() for line in m.group(1).splitlines())


def _declared() -> tuple[dict[str, ast.FunctionDef], list[str]]:
    """The block's methods, parsed as Python stubs, and its attribute names."""
    code = _block()
    methods: dict[str, ast.FunctionDef] = {}
    # the return annotation is optional in the match, so a method written without one is parsed (and its
    # missing annotation fails its case) rather than dropped
    for m in re.finditer(r"^    def (\w+)\((.*?)\)(?:[ \t]*->[ \t]*([^\n]+?))?[ \t]*$", code, re.S | re.M):
        name, params, ret = m.groups()
        arrow = f" -> {ret}" if ret else ""
        stub = ast.parse(f"def {name}({' '.join(params.split())}){arrow}: ...").body[0]
        assert isinstance(stub, ast.FunctionDef)
        assert name not in methods, f"§4.3 declares {name} twice"
        methods[name] = stub
    attrs = re.findall(r"^    (\w+): ", code, re.M)
    defs = re.findall(r"^    def (\w+)", code, re.M)
    missed = sorted(set(defs) - set(methods))
    assert sorted(defs) == sorted(methods), f"§4.3 declares methods the parse missed: {missed}"
    return methods, attrs


def _doc_params(fn: ast.FunctionDef) -> list[tuple[str, str, str | None, str | None]]:
    a = fn.args
    out = []
    kinds = [(p, "POSITIONAL_OR_KEYWORD") for p in a.args] + [(p, "KEYWORD_ONLY") for p in a.kwonlyargs]
    pos_defaults = [None] * (len(a.args) - len(a.defaults)) + list(a.defaults)
    defaults = pos_defaults + list(a.kw_defaults)
    for (p, kind), d in zip(kinds, defaults, strict=True):
        out.append(
            (
                p.arg,
                kind,
                ast.unparse(p.annotation) if p.annotation else None,
                repr(ast.literal_eval(d)) if d is not None else None,
            )
        )
    return out


def _real_params(sig: inspect.Signature) -> list[tuple[str, str, str | None, str | None]]:
    out = []
    for p in sig.parameters.values():
        ann = None if p.annotation is inspect.Parameter.empty else str(p.annotation)
        default = None if p.default is inspect.Parameter.empty else repr(p.default)
        out.append((p.name, p.kind.name, ann, default))
    return out


def _real_ret(sig: inspect.Signature) -> str | None:
    return None if sig.return_annotation is inspect.Signature.empty else str(sig.return_annotation)


METHODS, ATTRS = _declared()


def test_the_block_is_read():
    # the parse found the block's members, not nothing: a reworded fence would otherwise pass every case
    assert {"launch", "classify", "read_transcript", "mail"} <= set(METHODS)
    assert {"name", "label", "state_source"} <= set(ATTRS)


def test_the_retired_members_are_gone():
    # TD-2475: the block once declared members no adapter has
    assert not {"launch_cmd", "classify_pane", "quirks", "state_source"} & set(METHODS)


@pytest.mark.parametrize("name", sorted(METHODS))
def test_every_declared_method_exists_with_its_signature(name):
    fn = METHODS[name]
    assert fn.returns is not None, f"§4.3 declares {name}() with no return annotation"
    want_params, want_ret = _doc_params(fn), ast.unparse(fn.returns)
    seen = []
    for cls in CLASSES:
        member = getattr(cls, name, None)
        if not callable(member):
            continue
        sig = inspect.signature(member)
        got = (_real_params(sig), _real_ret(sig))
        if got == (want_params, want_ret):
            return
        seen.append(f"{cls.__name__}{sig}")
    assert seen, f"§4.3 declares {name}(), which no adapter and not the protocol has"
    pytest.fail(f"§4.3 declares {name}({ast.unparse(fn.args)}) -> {want_ret}; the code has " + "; ".join(seen))


@pytest.mark.parametrize("name", sorted(ATTRS))
def test_every_declared_attribute_exists(name):
    assert any(
        name in getattr(cls, "__annotations__", {}) or (hasattr(cls, name) and not callable(getattr(cls, name)))
        for cls in CLASSES
    ), f"§4.3 declares the attribute {name}, which no adapter and not the protocol has"


def _protocol_members() -> set[str]:
    """Every member the `Adapter` protocol declares, in code or in its comment's list of optional ones."""
    src = inspect.getsource(adapters.Adapter)
    listed = set(re.findall(r"^    #   (\w+)[(:]", src, re.M))
    own = {n for n in vars(adapters.Adapter) if not n.startswith("_")} | set(adapters.Adapter.__annotations__)
    return (listed | own | set(adapters.OPTIONAL_METHODS)) - {n for n in vars(Protocol)}


def test_the_protocols_members_are_all_in_the_block():
    # the other direction (TD-2475 review): a member an adapter's author is told of only in `adapters.py` is one the
    # section they build from leaves out
    members = _protocol_members()
    assert {"explain", "spend", "rule_matches", "cadence_hook_line"} <= members, "the protocol's list was not read"
    missing = sorted(members - set(METHODS) - set(ATTRS))
    assert not missing, f"§4.3's block leaves out the protocol's {missing}"


def test_spend_has_one_return_shape_the_adapters_return():
    """§4.3 *Spend per turn* and its Protocol block both give `spend` the dict the adapters return,
    `{turns, cursors, reason}`, never a `(turns, cursors)` tuple (TD-2825)."""
    text = section("4.3")
    assert "(turns, cursors)" not in text
    assert "`spend(profile, cursors) -> {turns, cursors, reason}`" in text
    assert "{turns, cursors, reason}, each turn's four token kinds" in text
    for cls in (ClaudeCodeAdapter, GeminiAdapter):
        assert set(cls().spend("nope", {})) == {"turns", "cursors", "reason"}
