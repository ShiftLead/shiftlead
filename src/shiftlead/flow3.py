"""A format-3 flow: its reader and its check (design §4.9c *A flow is records, not prose*, *A flow is usable only
when it flows*, *The built-in flows*; TD-2047, from TD-1954's trial checker).

A format-3 `flow.yml` is stages of one kind each, every outcome with one destination. This module reads one and says
whether it flows (rules 1 to 10), which stages carry the builder's independent review (rule 11), what warns and what
goes to the person. It writes nothing and starts nothing: until the cut-over (§4.9e) no team runs a format-3 flow, and
a team's flow name resolves to the first shape's built-ins (`shiftlead.flowdefs`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

import yaml

from sessionorc import adapters, briefs, cadence, ledgerboard, paths, teamstore
from shiftlead import audit_globs, code_size, coverage, flow_added, repoconfig

FORMAT = 3
FILE = "flow.yml"
PACKAGE_DIR = Path(__file__).resolve().parent / "flows3"
STANDARD_DIR = Path(__file__).resolve().parent / "briefs" / "standard"
REPO_DIR = Path(".shiftlead") / "flows"
BUILTIN = ("design-wise", "build-review", "build")
OUTCOMES = {
    "design": ("work-pushed", "no-design-needed"),
    "build": ("work-pushed", "design-needs-changing", "not-needed"),
    "review": ("ship", "changes-wanted"),
}
OTHER = "other"
FIXED = ("person", "done", "merge")  # destinations no stage may be named
CAN_MERGE = ("work-pushed", "ship")
WRITES = ("design", "build")
TOP_KEYS = ("format", "name", "max-moves", "stages", "audits")
STAGE_KEYS = ("name", "does", "model", "takes", "only-when", "prompts", "brief", "also")
AUDIT_KEYS = (
    "name",
    "model",
    "every",
    "touching",
    "batch",
    "coverage",
    "fixes",
    "size",
    "list",
    "prompts",
    "brief",
    "also",
)
# the keys of a built-in flow's audits a repo sets in `.shiftlead.yml`'s `flows:`: how often each runs, and its
# paths and tools (§4.9c *A repo sets a built-in flow's audits without copying it*, TD-3160)
REPO_KEYS = ("every", "touching", "batch", "fixes", "coverage", "size")
# the last key of a built-in's text as a repo sets it: the keys it set, by audit. Not in `TOP_KEYS`: no flow file has it
REPO_SET = "repo-set"
# whether a stage's or an audit's session keeps its permission prompts (§4.9c, §4.2a, TD-2813), `skip` where left out
PROMPTS = ("skip", "ask", "all")
TAKES = ("design-first", "other", "any")
ROUTE_HEADS = {
    "design-first": "Entries that need a design first",
    "other": "Entries ready to build",
    "any": "Every entry",
}
ROUTE_OTHER = "Reached only by other outcomes"
MAX_MOVES = 25
NEVER = "never"  # an audit turned off (§4.9c, TD-3644)
EVERY = re.compile(r"[1-9]\d* (merged-pull-requests|hours|days)|never")
TIMED = re.compile(r"[1-9]\d* (hours|days)")
STANDARD = briefs.STANDARD  # the standard briefs, each with its kind (§4.9c *What a stage's session is told*)
BRIEF_NAME = briefs.NAME

Reader = Callable[[Path], "str | None"]


@dataclass
class Checked:
    """What the check found: `problems` keep the flow from being usable; `info` is what it says of a usable one."""

    problems: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return not self.problems


KEY_MAX = 20
"""A stage key's length where a flow is saved (§4.9c rule 7): its session's name `<key>-<id>` fits `naming.slug`'s 32
for an entry id of up to 11 characters."""


def key_of(name: Any) -> str:
    """A stage's key: its name in lower case with spaces as hyphens (§4.9c *A stage's key is its name*)."""
    return str(name).strip().lower().replace(" ", "-")


def model_families() -> tuple[str, ...]:
    """Every model family a registered adapter names (§4.2b `models`): what the Tools page can list. An adapter asked
    with no plan offers its whole list; one that does not answer adds nothing."""
    adapters.load_all()
    return tuple(dict.fromkeys(f for name in adapters.names() for f in tool_families(name)))


def tool_families(tool: str) -> tuple[str, ...]:
    """The model families one tool's adapter names, asked with no plan; none where it has no adapter here or no read."""
    try:
        offer = adapters.get(tool).models(Path("/nonexistent"), None)
        return tuple(offer.get("families") or ())
    except Exception:  # noqa: BLE001 — a third-party adapter's read is no reason to refuse every flow
        return ()


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


org_briefs = briefs.org_dir
brief_kind = briefs.kind_of


def standard_briefs() -> list[dict[str, Any]]:
    """The standard briefs as the Briefs page draws them, read-only (§4.5a *Briefs page*)."""
    return [
        {"name": name, "kind": kind, "text": briefs.body_of(_read(STANDARD_DIR / f"{name}.md") or "")}
        for name, kind in STANDARD.items()
    ]


def offered(kind: str) -> list[dict[str, Any]]:
    """The briefs a stage or audit of `kind` may pick (§4.9c): the standard ones of that kind, then the person's own."""
    return [
        *({**b, "source": "standard"} for b in standard_briefs() if b["kind"] == kind),
        *({**b, "source": "own"} for b in briefs.own() if b["kind"] == kind),
    ]


def _brief_problem(name: Any, kind: str, place: str, flow_dir: Path | None, read: Reader) -> str | None:
    """Why `brief: name` cannot serve a stage or audit of `kind` from a flow in `place` (rule 10), or None."""
    if not isinstance(name, str) or not BRIEF_NAME.fullmatch(name):
        return f"`brief: {name}` is not a brief's name"
    a_kind = f"an {kind}" if kind == "audit" else f"a {kind}"
    if name in STANDARD:
        return (
            None
            if STANDARD[name] == kind
            else f"`brief: {name}` is the standard {STANDARD[name]} brief, not {a_kind} one"
        )
    text = read(flow_dir / "briefs" / f"{name}.md") if flow_dir is not None and place != "package" else None
    if text is None and place == "repo":
        if _read(org_briefs() / f"{name}.md") is not None:
            return f"`brief: {name}` is one of the org's, which a repo's flow may not name"
        return f"`brief: {name}` is no standard brief and not in this flow's briefs/"
    if text is None and place != "package":
        text = _read(org_briefs() / f"{name}.md")
    if text is None:
        return f"`brief: {name}` is no standard brief and no brief of the person's own"
    got = brief_kind(text)
    if got is None:
        return f"`brief: {name}` writes no `kind:` in its front matter"
    return None if got == kind else f"`brief: {name}` is a {got} brief, not {a_kind} one"


def check(  # noqa: C901 — TD-3725
    doc: Any,
    *,
    place: str = "file",
    flow_dir: Path | None = None,
    repo_root: Path | str | None = None,
    read: Reader | None = None,
    saving: bool = False,
    added: Mapping[str, str | None] | None = None,
) -> Checked:
    """§4.9c's check of a parsed `flow.yml`. `place` is `package`, `org`, `repo` or `file` (rule 10's brief lookup);
    `repo_root`, where given, is the repo the flow is checked against (a `merge` destination needs its gate).
    `saving` is true where the flow is saved (the page's save and its preview, `ao flow check`), never on a read: it
    alone names a stage key past `KEY_MAX` (rule 7), so a flow saved before that rule keeps running. `added` holds, by
    audit key, why the brief of an audit a repo adds, a file of the repo, cannot serve it, or None where it can
    (`lay`)."""
    out = Checked()
    bad, info = out.problems, out.info
    reader = read or _read
    if not isinstance(doc, dict) or not isinstance(doc.get("stages"), list) or not doc["stages"]:
        bad.append("the file needs a `stages:` list with at least one stage")
        return out
    for k in doc:
        if k not in TOP_KEYS:
            bad.append(f"unknown key at the top: `{k}`")
    if doc.get("format") != FORMAT or isinstance(doc.get("format"), bool):
        bad.append("`format: 3` is required")
    mm = doc.get("max-moves", MAX_MOVES)
    if not isinstance(mm, int) or isinstance(mm, bool) or mm < 2:
        bad.append("`max-moves` is a whole number, 2 or more (rule 9)")
    models = model_families()
    audits = _audits(doc.get("audits"), models, place, flow_dir, reader, bad, added or {})
    stages, takes = _stages(doc["stages"], audits, models, place, flow_dir, reader, bad)
    _fixes(doc.get("audits"), stages, bad)
    for kind, who in takes.items():
        if len(who) != 1:
            tip = "; a flow with no design stage writes `takes: any` on its first build stage" if not who else ""
            bad.append(f"new `{kind}` entries need exactly one stage that takes them; found {len(who)}{tip} (rule 6)")
    for st in stages.values():
        for o in (*OUTCOMES[st["kind"]], OTHER):
            _move(st, o, st["outs"].get(o, "person"), stages, audits, bad)
    if saving:
        for key, st in stages.items():
            if len(key) > KEY_MAX:
                bad.append(
                    f"{st['name']}: its key `{key}` is {len(key)} characters, more than {KEY_MAX}, so its session's "
                    "name would be cut: rename the stage (rule 7)"
                )
    _loops(stages, bad)
    _reach(stages, takes, bad, info)
    if repo_root is not None and any(st["merges"] for st in stages.values()) and not cadence.holds(repo_root):
        bad.append(
            f"it goes to merge, and {Path(repo_root).name} has no pinned agent-cadence, so no merge gate serves it"
        )
    info.append(f"an entry goes to the person after {mm} moves between stages, wherever it is")
    for st in stages.values():
        if st["asks"]:
            info.append(f"{st['name']}: goes to the person on {', '.join(st['asks'])}")
    for name in audits.values():
        info.append(f"{name}: an audit on its clock; `other` goes to the person")
    info.extend(_old_batches(doc.get("audits")))
    out.problems[:] = list(dict.fromkeys(bad))
    out.info[:] = list(dict.fromkeys(info))
    return out


def _audits(  # noqa: C901 — TD-3725
    raw: Any,
    models: Collection[str],
    place: str,
    flow_dir: Path | None,
    read: Reader,
    bad: list[str],
    added: Mapping[str, str | None] = MappingProxyType({}),
) -> dict[str, str]:
    audits: dict[str, str] = {}
    if raw is None:
        return audits
    if not isinstance(raw, list):
        bad.append("`audits:` is a list")
        return audits
    for i, a in enumerate(raw, 1):
        if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not a["name"].strip():
            bad.append(f"audit {i} has no name (rule 10)")
            continue
        name = str(a["name"])
        for k in a:
            if k not in AUDIT_KEYS:
                bad.append(f"{name}: unknown key `{k}`; an audit has {', '.join(AUDIT_KEYS)} (rule 10)")
        if a.get("model") not in models:
            bad.append(f"{name}: model must be one of {', '.join(models)} (rule 10)")
        if (why := _prompts_problem(a)) is not None:
            bad.append(f"{name}: {why} (rule 10)")
        if not EVERY.fullmatch(str(a.get("every", ""))):
            bad.append(
                f"{name}: `every` is written like `10 merged-pull-requests`, `6 hours`, `1 days` or `never` (rule 10)"
            )
        if "touching" in a:
            every = str(a.get("every", ""))
            if every != NEVER and not every.endswith(" merged-pull-requests"):
                bad.append(
                    f"{name}: `touching:` stands only beside a count of merged pull requests or `never` (rule 10)"
                )
            elif why := audit_globs.problem(a["touching"]):
                bad.append(f"{name}: `touching:` {why} (rule 10)")
        if "batch" in a and (why := _batch_problem(a["batch"])) is not None:
            bad.append(f"{name}: `batch:` {why} (rule 10)")
        if "coverage" in a:
            if why := coverage.problem(a["coverage"]):
                bad.append(f"{name}: `coverage:` {why} (rule 10)")
            elif "batch" not in a:
                bad.append(
                    f"{name}: `coverage:` stands only beside `batch:`: its findings are read line by line (rule 10)"
                )
        if "list" in a:
            bad += [f"{name}: {why} (rule 10)" for why in _list_problems(a)]
        elif a.get("brief") == "waste":
            bad.append(f"{name}: the `waste` brief needs `list:`: it brings the person one list (rule 10)")
        if "size" in a and (why := code_size.problem(a["size"])) is not None:
            bad.append(f"{name}: `size:` {why} (rule 10)")
        if not a.get("brief"):
            bad.append(
                f"{name}: an audit needs a `brief:`: docs, tests, code, waste, or a brief of the person's own (rule 10)"
            )
        elif why := (
            added[key_of(name)] if key_of(name) in added else _brief_problem(a["brief"], "audit", place, flow_dir, read)
        ):
            bad.append(f"{name}: {why} (rule 10)")
        if key_of(name) in audits or key_of(name) in FIXED:
            bad.append(f"{name}: the name is already used, or is a reserved word (rule 7)")
        audits[key_of(name)] = name
    return audits


class Batch(NamedTuple):
    """An audit's `batch:` limit on one entry: its findings, and the different files their `<where>`s name."""

    findings: int
    files: int


OLD_BATCH_FILES = 3  # what `{by: cause, max: <n>}`, written before TD-4407, reads as beside its `max`


def _batch_problem(raw: Any) -> str | None:
    """Why an audit's `batch:` is neither `{findings: <n>, files: <m>}`, each from 1, nor the older `{by: cause, max:
    <n>}` (rule 10, TD-4407), or None."""
    keys = set(raw) if isinstance(raw, Mapping) else set()
    if keys == {"by", "max"}:
        if raw.get("by") != "cause":
            return f"batches `by: cause`, not {raw.get('by')!r}"
        counted = ("max",)
    elif keys == {"findings", "files"}:
        counted = ("findings", "files")
    else:
        return "is `{findings: <n>, files: <m>}`, each from 1"
    for k in counted:
        n = raw.get(k)
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            return f"`{k}` is a whole number from 1, not {n!r}"
    return None


def batch_of(audit: Mapping[str, Any]) -> Batch | None:
    """An audit's `batch:` limit on one entry (§4.9c *Findings worked together share an entry*, TD-4407), or None
    where the audit has no `batch:` or one the check refuses."""
    raw = audit.get("batch")
    if raw is None or _batch_problem(raw) is not None:
        return None
    return Batch(raw["max"], OLD_BATCH_FILES) if "max" in raw else Batch(raw["findings"], raw["files"])


def _old_batches(audits: Any) -> list[str]:
    """What the check warns of the audits of `audits` whose `batch:` is in the older form."""
    out = []
    for a in audits if isinstance(audits, list) else []:
        if isinstance(a, Mapping) and isinstance(raw := a.get("batch"), Mapping) and set(raw) == {"by", "max"}:
            got = batch_of(a)
            if got is None:  # refused already, as a problem
                continue
            out.append(
                f"warning: {a.get('name')}: `batch: {{by: cause, max: {got.findings}}}` is the older form, read "
                f"as `{{findings: {got.findings}, files: {got.files}}}`"
            )
    return out


def _list_problems(audit: Mapping[str, Any]) -> list[str]:
    """Why an audit's `list: <n>` cannot stand where it does (rule 10, TD-3645): `n` a whole number from 1, beside a
    clock of hours or days or `never`, and beside none of `touching:`, `batch:`, `fixes:` and `coverage:`."""
    out = []
    n = audit.get("list")
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        out.append(f"`list:` is a whole number of findings from 1, not {n!r}")
    every = str(audit.get("every", ""))
    if every.endswith(" merged-pull-requests"):
        out.append("`list:` stands only beside hours, days or `never`, not a count of merged pull requests")
    out += [f"`{k}:` is refused beside `list:`" for k in ("touching", "batch", "fixes", "coverage") if k in audit]
    return out


def list_of(audit: Mapping[str, Any]) -> int | None:
    """An audit's `list:`, the most findings its one list holds (§4.9c *An audit looks for work that earns too
    little*, TD-3645), or None where the audit has none or one that is no number from 1."""
    n = audit.get("list")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def _fixes(raw: Any, stages: Mapping[str, dict[str, Any]], bad: list[str]) -> None:
    """Rule 10 on each audit's `fixes: {paths: [<globs>], to: <review stage>}` (§4.9c *An audit may fix the docs
    itself*, TD-3039): `paths` a list of globs, and `to` a review stage of the flow that runs on every pull request,
    never one with `only-when`, since the fix pull request it reads would otherwise pass no stage at all."""
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict) or "fixes" not in a or not isinstance(a.get("name"), str):
            continue
        name, fx = a["name"], a["fixes"]
        if not isinstance(fx, dict):
            bad.append(f"{name}: `fixes:` is written `{{paths: [<globs>], to: <review stage>}}` (rule 10)")
            continue
        for k in fx:
            if k not in ("paths", "to"):
                bad.append(f"{name}: unknown key `{k}` in `fixes:`; it has paths and to (rule 10)")
        if why := audit_globs.problem(fx.get("paths")):
            bad.append(f"{name}: `fixes:` `paths` {why} (rule 10)")
        to = fx.get("to")
        st = stages.get(key_of(to)) if isinstance(to, str) and to.strip() else None
        if st is None or st["kind"] != "review":
            bad.append(f"{name}: `fixes:` `to` names a review stage of this flow, not {to!r} (rule 10)")
        elif st["only"]:
            bad.append(
                f"{name}: `fixes:` `to` names {st['name']}, which reads only some pull requests (`only-when`); "
                "name a review stage that reads every one (rule 10)"
            )


def _prompts_problem(raw: Mapping[str, Any]) -> str | None:
    """Why a stage's or an audit's `prompts:` is not one of its words (§4.9c), or None where it is one or left out."""
    word = raw.get("prompts")
    if word is None or (isinstance(word, str) and word in PROMPTS):
        return None
    return f"`prompts` is one of {', '.join(PROMPTS)}, not {word!r}"


def prompts_of(raw: Mapping[str, Any]) -> str | None:
    """The word a stage's or an audit's launch gives `create` as `permission_prompts` (§4.9e *A stage's `prompts`
    rides the record and its launch record*): `ask` or `all`, else None, which launches as `skip`."""
    word = raw.get("prompts")
    return word if word in ("ask", "all") else None


def _stages(  # noqa: C901 — TD-3725
    raw: list,
    audits: Mapping[str, str],
    models: Collection[str],
    place: str,
    flow_dir: Path | None,
    read: Reader,
    bad: list[str],
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    stages: dict[str, dict[str, Any]] = {}
    takes: dict[str, list[str]] = {"design-first": [], "other": []}
    for i, st in enumerate(raw, 1):
        if not isinstance(st, dict) or not isinstance(st.get("name"), str) or not st["name"].strip():
            bad.append(f"stage {i} has no name (rule 7)")
            continue
        name, kind = str(st["name"]), st.get("does")
        key = key_of(name)
        if key in stages or key in FIXED or key in audits:
            bad.append(f"{name}: the name is already used, or is a reserved word (rule 7)")
            continue
        if not isinstance(kind, str) or kind not in OUTCOMES:
            hint = "; an audit goes in the `audits:` list" if kind in ("audit", "hunt") else ""
            hint = "; merge is a destination, not a stage" if kind == "merge" else hint
            hint = "; a stage does one kind of work, so write two stages" if isinstance(kind, list) else hint
            bad.append(f"{name}: `does` must be one of {', '.join(OUTCOMES)}{hint} (rule 7)")
            continue
        if st.get("model") not in models:
            bad.append(f"{name}: model must be one of {', '.join(models)} (rule 7)")
        outs: dict[str, Any] = {}
        for k, v in st.items():
            if k in STAGE_KEYS:
                continue
            if k in OUTCOMES[kind] or k == OTHER:
                outs[k] = v
            elif any(k in o for o in OUTCOMES.values()):
                bad.append(
                    f"{name}: `{k}` is not an outcome of a {kind} stage; its outcomes are "
                    f"{', '.join(OUTCOMES[kind])} and {OTHER} (rule 2)"
                )
            else:
                bad.append(f"{name}: unknown key `{k}`")
        t = st.get("takes")
        if t is not None and t not in TAKES:
            bad.append(f"{name}: takes must be {', '.join(TAKES)}")
        elif t and kind == "review":
            bad.append(f"{name}: a review stage cannot take new entries; it reads work another stage pushed (rule 6)")
        elif t:
            for k in takes:
                if t in (k, "any"):
                    takes[k].append(name)
        only = st.get("only-when")
        if only is not None and (kind != "review" or only != "protected-files"):
            bad.append(f"{name}: `only-when: protected-files` is the one value, and only on a review stage")
        if (why := _prompts_problem(st)) is not None:
            bad.append(f"{name}: {why}")
        if st.get("brief") is not None and (why := _brief_problem(st["brief"], kind, place, flow_dir, read)):
            bad.append(f"{name}: {why} (rule 10)")
        if st.get("also") is not None and not isinstance(st["also"], str):
            bad.append(f"{name}: `also:` is text")
        stages[key] = {
            "name": name,
            "kind": kind,
            "model": st.get("model"),
            "outs": outs,
            "edges": [],
            "asks": [],
            "ends": False,
            "merges": False,
            "only": only is not None,
        }
    return stages, takes


def _move(  # noqa: C901 — TD-3725
    st: dict[str, Any],
    where: str,
    value: Any,
    stages: Mapping[str, dict[str, Any]],
    audits: Mapping[str, str],
    bad: list[str],
    *,
    top: bool = True,
) -> None:
    """Read one destination of `st` and record its move (§4.9c *Where an outcome goes*; rules 1 and 5)."""
    name, limit, answers, refused = st["name"], None, None, None
    if isinstance(value, dict):
        if "to" not in value or set(value) - {"to", "limit", "answers", "refused"}:
            bad.append(
                f"{name}: `{where}` must be a destination, {{to: …, limit: n}}, {{to: merge, refused: …}} "
                "or {to: person, answers: {…}}"
            )
            return
        limit, answers, refused, value = value.get("limit"), value.get("answers"), value.get("refused"), value["to"]
        if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 1):
            bad.append(f"{name}: `{where}`: a limit is a whole number, 1 or more")
            return
        if answers is not None and value != "person":
            bad.append(f"{name}: `{where}`: answers belong only with `to: person`")
        if refused is not None and value != "merge":
            bad.append(f"{name}: `{where}`: `refused` belongs only with `to: merge`")
        if limit is not None and isinstance(value, str) and value in FIXED:
            tip = "; put it on `refused`" if value == "merge" else ""
            bad.append(f"{name}: `{where}`: a limit sits on a move to a stage, not to `{value}`{tip}")
    if not isinstance(value, str):
        bad.append(f"{name}: `{where}` has no readable destination")
        return
    to = value if value in FIXED else key_of(value)
    outcome = where.split(".")[0]
    if to == "merge":
        if not top:
            bad.append(f"{name}: `{where}`: a refused merge cannot go to merge again")
        elif outcome not in CAN_MERGE:
            bad.append(f"{name}: `{where}`: only `work-pushed` or `ship` can go to merge (rule 1)")
        else:
            st["ends"] = st["merges"] = True
            _move(st, f"{outcome}.refused", "person" if refused is None else refused, stages, audits, bad, top=False)
    elif to == "person":
        st["asks"].append(where)
        if outcome in CAN_MERGE and top:
            st["ends"] = True
        if answers is not None and not isinstance(answers, dict):
            bad.append(f"{name}: `{where}`: answers are a mapping of a label to a stage")
            answers = None
        for label, a in (answers or {}).items():
            if ledgerboard.waiting_only(str(label)):
                bad.append(
                    f"{name}: `{where}`: the answer {label!r} only waits, and a flow's answers all lift: give it "
                    "another label"
                )
            got = a if isinstance(a, str) and a in FIXED else key_of(a)
            if got in stages:
                st["edges"].append((where, got, "person"))
            elif got != "person":
                bad.append(f"{name}: `{where}`: the answer {label!r} goes to `{got}`, which is not a stage (rule 1)")
    elif to == "done":
        tip = (
            "send it to merge, a stage or the person" if outcome in CAN_MERGE else "leave it out, or send it to a stage"
        )
        bad.append(f"{name}: `{where}: done` is not a destination; {tip} (rule 5)")
    elif to in audits:
        bad.append(f"{name}: `{where}` goes to the audit `{to}`; an audit starts on its clock (rule 1)")
    elif to not in stages:
        bad.append(f"{name}: `{where}` goes to `{to}`, which is not a stage (rule 1)")
    else:
        st["edges"].append((where, to, limit))


def route_lines(stages: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The route map's lines (§4.9d *The route map draws the flow as lines*), derived from a flow's stages and never
    stored: a line per way in, following `work-pushed` (a design or build stage) or `ship` (a review stage) until
    `merge`, the person or a stage already on the line. `end` is `merged`, `you`, `back` (to `back_to`) or None where
    the flow names no next stop. A stage on no line is on a last line, `other`, in the flow's order."""
    rows = {key_of(s.get("name")): s for s in stages}
    out: list[dict[str, Any]] = []
    for key, row in rows.items():
        if (head := ROUTE_HEADS.get(str(row.get("takes")))) is None:
            continue
        stops: list[str] = []
        end, back_to, at = None, None, key
        while at in rows:
            stops.append(at)
            value = rows[at].get("ship" if rows[at].get("does") == "review" else "work-pushed")
            value = value.get("to") if isinstance(value, Mapping) else value
            if not isinstance(value, str):
                break
            to = value if value in FIXED else key_of(value)
            if to in ("merge", "person"):
                end = "merged" if to == "merge" else "you"
                break
            if to in stops:
                end, back_to = "back", to
                break
            at = to
        out.append({"head": head, "stops": stops, "end": end, "back_to": back_to, "other": False})
    placed = {k for line in out for k in line["stops"]}
    if rest := [k for k in rows if k not in placed]:
        out.append({"head": ROUTE_OTHER, "stops": rest, "end": None, "back_to": None, "other": True})
    return out


def _loops(stages: Mapping[str, dict[str, Any]], bad: list[str]) -> None:
    """Rule 3: a route back to a stage, not through the person, carries a limit on one of its moves."""
    free = {k: [to for _, to, limit in st["edges"] if limit is None] for k, st in stages.items()}
    for start, st in stages.items():
        seen: set[str] = set()
        todo = list(free[start])
        while todo:
            k = todo.pop()
            if k == start:
                bad.append(f"{st['name']}: a loop through it has no limit on any of its moves (rule 3)")
                break
            if k not in seen:
                seen.add(k)
                todo += free[k]


def _reachable(stages: Mapping[str, dict[str, Any]], start: str, skip: Collection[str] = ()) -> set[str]:
    seen, todo = {start}, [start]
    while todo:
        for _, to, _limit in stages[todo.pop()]["edges"]:
            if to not in seen and to not in skip:
                seen.add(to)
                todo.append(to)
    return seen


def _skips_review(stages: Mapping[str, dict[str, Any]], key: str) -> bool:
    """Rule 11 for one stage: `merge` can be reached from it without passing a review stage that runs every time."""
    always = {k for k, st in stages.items() if st["kind"] == "review" and not st["only"]}
    return any(stages[k]["merges"] for k in _reachable(stages, key, always))


def independent_review(doc: Any) -> frozenset[str]:
    """The keys of the design and build stages rule 11 names: the home adds the cadence's independent review to what
    their sessions are told (§4.9c *The gate's review row needs no new input*). Reads a flow the check has passed."""
    bad: list[str] = []
    audits = _audits(doc.get("audits"), (), "file", None, lambda _p: None, bad)
    stages, _ = _stages(doc["stages"], audits, (), "file", None, lambda _p: None, bad)
    for st in stages.values():
        for o in (*OUTCOMES[st["kind"]], OTHER):
            _move(st, o, st["outs"].get(o, "person"), stages, audits, bad)
    return frozenset(k for k, st in stages.items() if st["kind"] in WRITES and _skips_review(stages, k))


def merges_alone(doc: Mapping[str, Any], key: str) -> bool:
    """Whether the design stage `key` of `doc` writes a design that merges by itself (§4.9c *A design begun after a
    build starts clean*): from it, `work-pushed` and then each review's `ship` reach merge or the person with no build
    stage on the way, and no answer of that person's names one. Elsewhere the design and the code share one pull
    request by the flow's own shape."""
    stages = {key_of(st.get("name")): st for st in doc.get("stages") or [] if isinstance(st, Mapping)}
    stage, outcome, seen = stages.get(key), "work-pushed", {key}
    if stage is None or stage.get("does") != "design":
        return False
    while True:
        raw = stage.get(outcome, "person")
        move = raw if isinstance(raw, Mapping) else {"to": raw}
        to = str(move.get("to"))
        if to == "merge":
            return True
        if to == "person":
            answers = move.get("answers") or {}
            return not any((stages.get(key_of(a)) or {}).get("does") == "build" for a in answers.values())
        to = key_of(to)
        stage = stages.get(to)
        if stage is None or stage.get("does") == "build" or to in seen:
            return False
        seen.add(to)
        outcome = "ship" if stage.get("does") == "review" else "work-pushed"


def way_in(doc: Mapping[str, Any], design: bool) -> str | None:
    """The key of the stage that takes a new entry of this kind (§4.9c *Ways in*)."""
    kind = "design-first" if design else "other"
    for st in doc.get("stages") or []:
        if isinstance(st, Mapping) and st.get("takes") in (kind, "any"):
            return key_of(st["name"])
    return None


def _kind_of_stage(doc: Mapping[str, Any], key: str, design: bool) -> str:
    """What the stage `key` of `doc` does; one the flow no longer has counts by the entry's `Kind:`."""
    for st in doc.get("stages") or []:
        if isinstance(st, Mapping) and key_of(st.get("name")) == key:
            return str(st.get("does"))
    return "design" if design else "build"


def sets_aside(
    record: Mapping[str, Any], doc: Mapping[str, Any], to: str, *, design: bool = False, live_check: bool = False
) -> bool:
    """Whether a move of `record`, at its stage now, to the stage `to` sets its build's work aside (§4.9c *A design
    begun after a build starts clean*): `to` is a design stage whose design merges by itself, and the last design or
    build stage the entry was in, this one and then each its history was moved from, was a build. A live check is
    never one."""
    if live_check or not merges_alone(doc, to):
        return False
    rows = [r.get("from") for r in reversed(record.get("history") or []) if isinstance(r, Mapping)]
    for key in (record.get("stage"), *rows):
        kind = _kind_of_stage(doc, str(key), design)
        if kind in WRITES:
            return kind == "build"
    return False


def _reach(
    stages: Mapping[str, dict[str, Any]], takes: Mapping[str, list[str]], bad: list[str], info: list[str]
) -> None:
    """Rules 4, 8 and 11, and the same-model warning."""
    for key, st in stages.items():
        if st["kind"] not in WRITES:
            continue
        reach = _reachable(stages, key)
        if not any(stages[k]["ends"] for k in reach):
            bad.append(f"{st['name']}: its pull request can never reach a merge or the person (rule 4)")
        for k in sorted(reach - {key}):
            if stages[k]["kind"] == "review" and stages[k]["model"] == st["model"]:
                info.append(f"warning: {stages[k]['name']} reviews on {st['model']}, the model {st['name']} writes on")
        if _skips_review(stages, key):
            info.append(
                f"{st['name']}: merge can be reached with no review that always runs, so its session runs the "
                "cadence's independent review first (rule 11)"
            )
    entered = {to for st in stages.values() for _, to, _limit in st["edges"]}
    entered |= {key_of(n) for who in takes.values() for n in who}
    for key, st in stages.items():
        if key not in entered:
            bad.append(f"{st['name']}: nothing can reach this stage (rule 8)")


def is_format3(text: str | None) -> bool:
    """Whether a `flow.yml`'s text writes `format: 3`: the reader takes a flow by that key (§4.9c)."""
    if text is None:
        return False
    try:
        data = repoconfig.parse_yaml(text)
    except yaml.YAMLError:
        return False
    return isinstance(data, dict) and data.get("format") == FORMAT and not isinstance(data.get("format"), bool)


def check_text(
    text: str,
    *,
    place: str = "file",
    flow_dir: Path | None = None,
    repo_root: Path | str | None = None,
    read: Reader | None = None,
    saving: bool = False,
) -> Checked:
    """`check` over a file's text; text that is no YAML is the one problem."""
    try:
        doc = repoconfig.parse_yaml(text)
    except yaml.YAMLError as e:
        return Checked(problems=[f"the file is not valid YAML: {e}"])
    got = check(doc, place=place, flow_dir=flow_dir, repo_root=repo_root, read=read, saving=saving)
    if flow_dir is not None and place in ("org", "repo") and flow_dir.name in BUILTIN:
        got.problems.append(f"{flow_dir.name} is a built-in flow's name: define your own under another name")
    return got


class _Dumper(yaml.SafeDumper):
    """Writes a destination on one line, as the built-ins do."""


class _Inline(dict):
    pass


_Dumper.add_representer(_Inline, lambda d, v: d.represent_mapping("tag:yaml.org,2002:map", v.items(), flow_style=True))


def _inline(value: Any) -> Any:
    return _Inline({k: _inline(v) for k, v in value.items()}) if isinstance(value, Mapping) else value


def render(doc: Mapping[str, Any]) -> str:
    """The `flow.yml` text of a flow, the same for the same flow: what Save writes of the page's, and a built-in as a
    repo sets it (`lay`). Top keys in the file's order, then any other, each destination inline."""
    out: dict[str, Any] = {k: doc[k] for k in TOP_KEYS if k in doc}
    out.update({k: v for k, v in doc.items() if k not in out})
    for group in ("stages", "audits"):
        if isinstance(out.get(group), list):
            out[group] = [
                {k: _inline(v) for k, v in row.items()} if isinstance(row, Mapping) else row for row in out[group]
            ]
    return yaml.dump(out, Dumper=_Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)


@dataclass(frozen=True)
class RepoFlows:
    """The `flows:` of a repo's `.shiftlead.yml` as its file was read (§4.9c *A repo sets a built-in flow's audits
    without copying it*, TD-3160): `value` whatever stands there where it is `written`, and `problem` why the file
    itself could not be taken. A file git could not read is none of these (`stage_fetch.repo_flows_at`)."""

    value: Any = None
    written: bool = False
    problem: str | None = None
    # the brief files the audits it adds name (`flow_added.wanted`), by path: their text, None where there is none
    briefs: Mapping[str, str | None] = field(default_factory=dict)


def repo_flows(text: str | None) -> RepoFlows:
    """The `flows:` of a `.shiftlead.yml`'s text (None: no file, so no settings). The file's other keys are the
    loader's to judge (`repoconfig.load_text`), so a wrong one there says nothing of the flows."""
    if text is None:
        return RepoFlows()
    try:
        data = repoconfig.parse_yaml(text)
    except (yaml.YAMLError, ValueError) as e:  # a date out of range is the parser's plain ValueError
        return RepoFlows(problem=f"{repoconfig.FILE}: the file is not valid YAML: {e}")
    if data is None:
        return RepoFlows()
    if not isinstance(data, dict):
        return RepoFlows(problem=f"{repoconfig.FILE}: its top level is no mapping of keys, so its `flows:` is not read")
    return RepoFlows(data["flows"], written=True) if "flows" in data else RepoFlows()


def repo_flows_in(directory: Path | str) -> RepoFlows:
    """The `flows:` of the `.shiftlead.yml` in `directory` as the file stands there, for `ao flow check --repo` and
    `ao org check`. Teams run the one at origin's default branch."""
    path = Path(directory).expanduser() / repoconfig.FILE
    try:
        got = repo_flows(path.read_text(encoding="utf-8"))
        texts = {p: flow_added.read_checkout(directory, p) for p in flow_added.wanted(got.value)}
        return replace(got, briefs=texts)
    except FileNotFoundError:
        return RepoFlows()
    except (OSError, UnicodeDecodeError) as e:
        return RepoFlows(problem=f"{repoconfig.FILE}: the file could not be read ({type(e).__name__})")


@dataclass
class Laid:
    """A built-in flow as a repo sets it: `text` what a team's copy holds, `doc` the flow with the settings that could
    be laid over it, and `checked` the whole check's answer, the settings' own problems first. `sets` is the keys that
    could be laid, by audit. With a problem `text` is the built-in's own, which nobody runs."""

    text: str
    doc: Any
    checked: Checked
    sets: dict[str, list[str]] = field(default_factory=dict)

    @property
    def problems(self) -> list[str]:
        return self.checked.problems


def lay(name: str, text: str, settings: RepoFlows, **how: Any) -> Laid:
    """The built-in `name`, its `text` as the package has it, as a repo's `settings` set its audits (§4.9c *A repo sets
    a built-in flow's audits without copying it*). With none for this flow the text is the package's, byte for byte;
    with some it is `render`'s, the same for the same inputs, with `repo-set:` last. `how` is the check's own
    (`repo_root`, `saving`). Every problem a setting makes opens with the repo file's name."""
    flow_dir = PACKAGE_DIR / name
    own = check_text(text, place="package", flow_dir=flow_dir, **how)
    bad, blocks = _repo_blocks(settings)
    if own.problems or name not in blocks:
        doc = None if own.problems else repoconfig.parse_yaml(text)
        return Laid(text, doc, Checked([*bad, *own.problems], own.info))
    doc = repoconfig.parse_yaml(text)
    at = f"{repoconfig.FILE}: flows.{name}"
    repo_set = _lay_audits(doc, blocks[name], at, bad)
    added = {
        key_of(a["name"]): flow_added.brief_problem(a["brief"], settings.briefs)
        for a in doc.get("audits") or []
        if "name" in repo_set.get(key_of(a["name"]), ())
        and isinstance(a.get("brief"), str)
        and a["brief"] not in STANDARD
    }
    got = check(doc, place="package", flow_dir=flow_dir, added=added, **how)
    bad += [f"{at}: {p}" for p in got.problems]
    if bad:
        return Laid(text, doc, Checked(bad, got.info), repo_set)
    doc[REPO_SET] = repo_set
    return Laid(render(doc), doc, got, repo_set)


def _repo_blocks(settings: RepoFlows) -> tuple[list[str], dict[str, Any]]:
    """The settings by built-in flow, and the problems that are no one flow's, so every built-in's."""
    if settings.problem is not None:
        return [settings.problem], {}
    if not settings.written:
        return [], {}
    at = f"{repoconfig.FILE}: flows"
    if not isinstance(settings.value, dict):
        return [f"{at}: {_no_mapping(settings.value, 'a mapping of built-in flows by name')}"], {}
    blocks = {str(k): v for k, v in settings.value.items()}
    bad = [
        f"{at}.{k}: no built-in flow has that name ({', '.join(BUILTIN)}); any other flow is changed in its own file"
        for k in blocks
        if k not in BUILTIN
    ]
    return bad, blocks


def _no_mapping(value: Any, wanted: str) -> str:
    return "has nothing under it" if value is None or value == {} else f"must be {wanted}, not {type(value).__name__}"


def _lay_audits(doc: dict[str, Any], block: Any, at: str, bad: list[str]) -> dict[str, list[str]]:  # noqa: C901 — TD-3725
    """Lay one flow's `block` over `doc`'s audits in place, adding to `bad` each setting that cannot be, and return the
    keys set by audit key, in the flow's order. A value replaces the flow's whole, in its place, or goes after the
    audit's last key, in `AUDIT_KEYS`' order; `null` takes the flow's key off. A block that writes `name:` adds an audit
    of the repo's own after the flow's (§4.9c *A repo adds an audit of its own to a built-in flow*), every key of it
    set."""
    if not isinstance(block, dict) or not block:
        bad.append(f"{at}: {_no_mapping(block, 'a mapping with `audits:`')}")
        return {}
    bad += [f"{at}.{k}: may not be set; a flow's block has `audits:` alone" for k in block if k != "audits"]
    if "audits" not in block:
        return {}
    at = f"{at}.audits"
    given = block["audits"]
    if not isinstance(given, dict) or not given:
        bad.append(f"{at}: {_no_mapping(given, 'a mapping of audits by key')}")
        return {}
    audits = {key_of(a["name"]): a for a in doc.get("audits") or []}
    stages = {key_of(st["name"]) for st in doc.get("stages") or []}
    spelt: dict[str, Any] = {}
    taken: dict[str, list[str]] = {}
    for written, keys in given.items():
        key, here = key_of(written), f"{at}.{written}"
        if key in spelt:
            bad.append(f"{here}: is the audit `{spelt[key]}` written a second time")
            continue
        spelt[key] = written
        if isinstance(keys, dict) and "name" in keys:
            have = {*stages, *audits}
            new = flow_added.audit(keys, key, key_of(keys["name"]), have, AUDIT_KEYS, here, bad)
            if new is not None:
                doc.setdefault("audits", []).append(new)
                audits[key], taken[key] = new, list(new)
            continue
        if key not in audits:
            has = ", ".join(audits) or "none"
            bad.append(f"{here}: the flow has no such audit; it has {has}; to add one, give it a `name:`")
            continue
        if not isinstance(keys, dict) or not keys:
            bad.append(f"{here}: {_no_mapping(keys, 'a mapping of ' + ', '.join(REPO_KEYS))}")
            continue
        bad += [f"{here}.{k}: may not be set; a repo sets {', '.join(REPO_KEYS)}" for k in keys if k not in REPO_KEYS]
        audit = audits[key]
        for k in (k for k in AUDIT_KEYS if k in REPO_KEYS and k in keys):
            if keys[k] is not None:
                audit[k] = keys[k]
            elif k in audit:
                del audit[k]
            else:
                bad.append(f"{here}.{k}: has nothing under it, and the flow sets no `{k}:` to take off")
                continue
            taken.setdefault(key, []).append(k)
        # hours or days take the built-in's `touching:` off, as the Flows page's unit change does (§4.9c, TD-3644)
        timed = "every" in taken.get(key, []) and TIMED.fullmatch(str(audit.get("every", "")))
        if timed and "touching" not in keys and "touching" in audit:
            del audit["touching"]
            taken[key].append("touching")
    return {k: taken[k] for k in audits if k in taken}


def shown(name: str, settings: RepoFlows) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """What a repo's `settings` do to the built-in `name`, as the Flows page draws it: the value of each key set, by
    audit, None for a key taken off, and the settings' problems for this flow."""
    if not settings.written and settings.problem is None:
        return {}, []
    laid = lay(name, _read(PACKAGE_DIR / name / FILE) or "", settings)
    audits = {key_of(a["name"]): a for a in (laid.doc or {}).get("audits") or []} if laid.sets else {}
    sets = {key: {k: audits[key].get(k) for k in keys} for key, keys in laid.sets.items()}
    return sets, _of_the_file(laid.problems)


def _of_the_file(problems: Iterable[str]) -> list[str]:
    return [p for p in problems if p.startswith(f"{repoconfig.FILE}: ")]


def settings_problems(settings: RepoFlows) -> list[str]:
    """Every problem of a repo's `flows:`, whichever built-in it is of, each once (`ao org check`)."""
    out: list[str] = []
    for name in BUILTIN:
        laid = lay(name, _read(PACKAGE_DIR / name / FILE) or "", settings)
        out += _of_the_file(laid.problems)
    return list(dict.fromkeys(out))


def place_of(path: Path) -> tuple[str, Path | None]:
    """Where a `flow.yml` sits: `(place, repo root)`, the root for a repo's flow alone."""
    d = path.resolve().parent
    if d.parent == PACKAGE_DIR:
        return "package", None
    if d.parent == (paths.home() / "flows").resolve():
        return "org", None
    if d.parent.parts[-2:] == REPO_DIR.parts:
        return "repo", d.parent.parent.parent
    return "file", None


def check_file(path: Path | str, *, repo: Path | str | None = None) -> Checked:
    """`ao flow check <file>`: a repo's flow is checked against its own repo unless `repo` names one. A built-in, by its
    file or by its name (an argument with no `/` that is no file), is checked as `<repo>/.shiftlead.yml` sets it, the
    file as it stands there, and as it is defined with no `repo`."""
    p, named = Path(path).expanduser(), str(path)
    if "/" not in named and not p.is_file() and named in BUILTIN:
        p = PACKAGE_DIR / named / FILE
    text = _read(p)
    if text is None:
        return Checked(problems=[f"{p}: cannot be read"])
    place, root = place_of(p)
    if place == "package" and repo is not None:
        return lay(p.resolve().parent.name, text, repo_flows_in(repo), repo_root=repo, saving=True).checked
    return check_text(text, place=place, flow_dir=p.resolve().parent, repo_root=repo or root, saving=True)


def in_use() -> bool:
    """Whether the format-3 flows are the ones teams run (§4.7 `ao flow list`, §4.9c *The Flows page*, TD-2467): once
    the cut-over's marker is written (§4.9e), read as `teamstore.first_shape_off` reads it."""
    return teamstore.first_shape_off()


def builtins(used: bool | None = None) -> list[dict[str, Any]]:
    """The format-3 built-ins, each `{name, source, usable, problems, format, in_use}`: none is in use until the
    cut-over (§4.9e), when they take the names. `used` is the caller's reading of `in_use`, read here without one."""
    used = in_use() if used is None else used
    out: list[dict[str, Any]] = []
    for name in BUILTIN:
        d = PACKAGE_DIR / name
        got = check_text(_read(d / FILE) or "", place="package", flow_dir=d)
        out.append(
            {
                "name": name,
                "source": str(d),
                "usable": got.usable,
                "problems": list(got.problems),
                "format": FORMAT,
                "in_use": used,
            }
        )
    return out


def coverage_on_node(doc: Any, team: str, node: str) -> str | None:
    """Why a team on `node` cannot follow a flow whose audit carries `coverage:` (§4.9c *Coverage*, TD-3040): the home
    measures in a tree of its own and hands the session a file there, which a session on a node cannot read."""
    for a in (doc.get("audits") or []) if isinstance(doc, Mapping) else []:
        if isinstance(a, Mapping) and "coverage" in a:
            return f"{a.get('name')} measures coverage on the home's host, and {team} runs on {node}"
    return None


def node_reasons(doc: Any, place: str, flow_dir: Path, team: str, node: str, read: Reader) -> tuple[list[str], bool]:
    """Why a team on `node` cannot follow this flow (§4.9c *An org flow or role is not usable by a team on a node*),
    with whether the answer is known: an org flow never reaches a node, and a repo's is read from the node's checkout
    through `read`, so a file it does not hold is *not followable* and a node that does not answer is *unknown*. An
    audit with `coverage:` is measured on the home's host, whatever the flow's place (TD-3040)."""
    if measured := coverage_on_node(doc, team, node):
        return [measured], True
    if place == "org":
        return [f"an org flow, and {team} runs on {node} — define it in the repo"], True
    if place != "repo":
        return [], True  # a package flow rides the wheel
    wanted = [flow_dir / FILE]
    named = [*(doc.get("stages") or []), *(doc.get("audits") or [])] if isinstance(doc, dict) else []
    for x in named:
        b = x.get("brief") if isinstance(x, dict) else None
        if isinstance(b, str) and b not in STANDARD:
            wanted.append(flow_dir / "briefs" / f"{b}.md")
    out: list[str] = []
    for p in wanted:
        try:
            if read(p) is None:
                out.append(f"{p.relative_to(flow_dir)} is not in {node}'s checkout")
        except (OSError, ValueError):
            return [f"{node} did not answer"], False
    return out, True
