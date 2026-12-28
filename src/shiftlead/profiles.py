"""Profiles: (adapter, account, model), declared once per host in `~/.shiftlead/profiles.yml` (design §4.2a).

```yaml
default: paul
profiles:
  paul:  {adapter: claude-code, account: paul,  model: opus,   config_dir: ~/.claude}
  grind: {adapter: claude-code, account: grind, model: sonnet, config_dir: ~/.claude-grind,
          permission_wait: 600, unattended_args: [--dangerously-skip-permissions]}
  api:   {adapter: claude-code, account: api-key, config_dir: ~/.claude-api,
          billing: metered,             # an API key: spend per turn, never a quota poll (design §4.2a)
          # per million tokens, one per kind; a cache kind left out is charged at `input`, the safe
          # side — most of a coding agent's input is cache reads at a tenth of the input rate
          prices: {input: 3, output: 15, cache_read: 0.3, cache_write: 3.75}}
```

`billing` (design §4.2a *How a profile is billed*, TD-151): `subscription` — the default, bound by the
account's quota windows — or `metered`, bound by an amount on its spend; `prices` only on a metered
profile, and none at all for a self-hosted model, whose reading is tokens.

With no file, one implicit profile named `default` uses the tool's own default config directory.

**On a switched host** (one with a `logins.yml`, §4.2b) the reader also answers from that file (design §4.9e *A
record's profile*, TD-2068): each login is a profile under its name (its `<tool>:<name>` key where two tools'
logins share the name), with its folder, account, billing, prices, arguments and pin, so a record whose
`profile` is a login's name reads as one whose profile it was. A name in both files is the login's; a profile with
no login of its name, a `shell` profile's above all, is answered as it is today.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from sessionorc import logins, paths, reading, yamltext

DEFAULT_ADAPTER = "claude-code"  # a profile that names none, and a team member with no profile (teams.create_params)
SHELL_ADAPTER = "shell"  # no agent: a profile may name it, a team session may not (teams.plan, TD-329)
DEFAULT_PERMISSION_WAIT = 600  # seconds; long enough to reach a phone (design §4.2)
PERMISSION_PROMPTS = ("skip", "ask", "all")  # §4.2a, TD-641, TD-823: the first is the default
BILLINGS = ("subscription", "metered")
PRICE_KINDS = ("input", "output", "cache_read", "cache_write")


@dataclass
class Profile:
    name: str
    adapter: str = DEFAULT_ADAPTER
    account: str = ""
    model: str | None = None
    config_dir: Path | None = None  # the tool's per-account config directory
    permission_wait: int = DEFAULT_PERMISSION_WAIT
    extra_args: list[str] = field(default_factory=list)
    unattended_args: list[str] = field(default_factory=list)
    permission_prompts: str = "skip"  # §4.2a: `ask` and `all` launch unattended without the adapter's skip flag
    billing: str = "subscription"  # §4.2a: or `metered` — never guessed from the directory or the environment
    prices: dict[str, float] = field(default_factory=dict)  # per million tokens, by kind; a metered profile's

    @property
    def metered(self) -> bool:
        return self.billing == "metered"

    @property
    def label(self) -> str:
        parts = [self.adapter, self.account or self.name]
        if self.model:
            parts.append(self.model)
        if self.metered:
            parts.append("metered")
        return " · ".join(parts)


def _billing(name: str, raw: dict) -> tuple[str, dict[str, float]]:
    """A profile's `billing` and `prices` (design §4.2a), checked: an unknown billing, prices on a
    subscription, an unknown token kind or a price that is not a number at or above zero is the
    file's error, named, never a guess — a wrong one pauses nothing or everything."""
    billing = str(raw.pop("billing", "subscription") or "subscription")
    if billing not in BILLINGS:
        raise ValueError(f"profiles.yml: {name}.billing is {' or '.join(BILLINGS)}, not {billing!r}")
    prices = raw.pop("prices", None)
    if prices is None:
        return billing, {}
    if billing != "metered":
        raise ValueError(f"profiles.yml: {name}.prices belongs to a metered profile (billing: metered)")
    if not isinstance(prices, dict):
        raise ValueError(f"profiles.yml: {name}.prices is a mapping of {', '.join(PRICE_KINDS)} to a price per million")
    out: dict[str, float] = {}
    for kind, v in prices.items():
        if kind not in PRICE_KINDS:
            raise ValueError(f"profiles.yml: {name}.prices.{kind} is not a token kind ({', '.join(PRICE_KINDS)})")
        if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
            raise ValueError(f"profiles.yml: {name}.prices.{kind} is a price per million tokens, not {v!r}")
        out[str(kind)] = float(v)
    return billing, out


def _arg_list(name: str, raw: dict, key: str) -> list[str]:
    """`extra_args` or `unattended_args` (§4.2a, TD-2718): a list of strings, none when absent or empty; anything
    else is the file's error, named — a string read as a list would pass each of its characters to the tool."""
    value = raw.pop(key, None)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(a, str) for a in value):
        raise ValueError(f"profiles.yml: {name}.{key} is a list of arguments, not {value!r}")
    return list(value)


def _is_wait(value: object) -> bool:
    """A permission wait as `ao login set` checks one (§4.2a, TD-2721): a whole number of seconds at least 0."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _permission_wait(name: str, raw: dict) -> int:
    """`permission_wait` (§4.2a, TD-2721): the default when absent; a whole number of seconds at least 0, else the
    file's error, named — `int()` read 3.7 as 3 and -5 as a hold the host agent timed out at once."""
    value = raw.pop("permission_wait", None)
    if value is None:
        return DEFAULT_PERMISSION_WAIT
    if not _is_wait(value):
        raise ValueError(f"profiles.yml: {name}.permission_wait is a whole number of seconds at least 0, not {value!r}")
    return value


def _permission_prompts(name: str, raw: dict) -> str:
    """`permission_prompts: skip | ask | all` (§4.2a, TD-641, TD-823), `skip` when absent; anything else is the file's
    error, named — a guess either way launches a member with or without its prompts."""
    word = raw.pop("permission_prompts", None)
    if word is None:
        return PERMISSION_PROMPTS[0]
    if word not in PERMISSION_PROMPTS:
        raise ValueError(f"profiles.yml: {name}.permission_prompts is skip, ask or all, not {word!r}")
    return str(word)


def _metered_dirs(profiles: dict[str, Profile]) -> None:
    """A metered profile's spend is read from every transcript under its config directory (§4.3), so
    the directory must be its account's alone: one with no `config_dir` would read the tool's
    default, and one sharing a directory with another account's profile would bill that account's
    turns to this one. Both are the file's error, named (TD-151)."""
    for p in profiles.values():
        if not p.metered:
            continue
        if p.config_dir is None:
            raise ValueError(
                f"profiles.yml: {p.name} is metered and names no config_dir — its spend is read from its own "
                "transcripts, so it needs a directory of its own (design §4.2a)"
            )
        for q in profiles.values():
            if q is not p and q.config_dir == p.config_dir and (q.account or q.name) != (p.account or p.name):
                raise ValueError(
                    f"profiles.yml: {p.name} is metered and shares config_dir {p.config_dir} with {q.name}, another "
                    "account — its spend would count that account's turns (design §4.2a)"
                )


def _adapter_rules(profiles: dict[str, Profile]) -> None:
    """The rules of the load that read a profile's adapter (design §4.2a, §4.3, TD-1550), naming no tool: a
    profile of an adapter that writes into its tool home (`own_home`) names a `config_dir` of its own — set, not
    that home, and shared only with profiles of the same account — and a metered profile of an adapter that
    reports no `spend` is refused, since its amount would bind nothing, and so is a metered profile on its adapter's
    `default_home` (TD-2812), whose spend would count every account's turns there, as the login writer's refusal
    says. The adapter is resolved here, lazily, since the adapters import this module; a profile whose adapter is
    not registered is checked by none."""
    from sessionorc import adapters

    for p in profiles.values():
        try:
            ad = adapters.get(p.adapter)
        except (KeyError, TypeError):  # not registered (or no name at all): no rule reads it
            continue
        own = getattr(ad, "own_home", None)
        if own is not None:
            mine = p.config_dir.resolve() if p.config_dir is not None else None
            shared = any(
                q is not p
                and q.config_dir is not None
                and q.config_dir.resolve() == mine
                and (q.account or q.name) != (p.account or p.name)
                for q in profiles.values()
            )
            if mine is None or mine == Path(own).expanduser().resolve() or shared:
                raise ValueError(f"profiles.yml: {p.name} needs a config_dir of its own ({p.adapter} writes into it)")
        if p.metered and not adapters.meters_spend(ad):
            raise ValueError(f"profiles.yml: {p.name} is metered, but {p.adapter} reports no spend")
        if p.metered and p.config_dir is not None and _default_home(p.adapter, p.config_dir):
            raise ValueError(
                f"profiles.yml: {p.name} is metered and its config_dir {p.config_dir} is {p.adapter}'s default home — "
                "its spend would count every turn there, another account's too (design §4.2a)"
            )


DEFAULT = "default"  # the placeholder profile's name: the tool's own home, for a record with no `profile`


def profiles_file() -> Path:
    return paths.home() / "profiles.yml"


def load(path: Path | None = None, *, with_logins: bool = True) -> tuple[dict[str, Profile], str]:
    """Return (profiles by name, default profile name); on a switched host the logins too (`_from_logins`), but for
    a reader of `profiles.yml` itself (the switch-over's, the Settings page's profile cards), `with_logins=False`.

    Inside `reading.one_reading()` the files are read once per reading (TD-3125): the `gate` RPC asks every adapter
    about every profile, and each question would otherwise parse `logins.yml` again and compare every login's folder.
    A load that raised raises again from the memo."""
    path = path or profiles_file()
    memo = reading.memo()
    if memo is None:
        return _load(path, with_logins)
    key = ("profiles.load", str(path), with_logins)
    if key not in memo:
        try:
            memo[key] = _load(path, with_logins)
        except Exception as e:  # noqa: BLE001 — kept and raised again to each caller of the reading
            memo[key] = e
    got = memo[key]
    if isinstance(got, Exception):
        raise got
    profiles, default = got
    return dict(profiles), default


def _load(path: Path, with_logins: bool) -> tuple[dict[str, Profile], str]:
    data = logins.load(path.parent) if with_logins else None
    kept = _from_logins(data)
    # the placeholder `default` stands only while no login of any tool, live or forgotten, holds the name (§4.9e
    # *A forgotten login's records*, TD-2287): a forgotten `default` is unknown, never the tool's own home
    placeholder = {} if DEFAULT in _names(data) else {DEFAULT: Profile(name=DEFAULT)}
    if not path.is_file():
        return {**placeholder, **kept}, DEFAULT
    data = yamltext.load_file(path) or {}
    out: dict[str, Profile] = {}
    for name, raw in (data.get("profiles") or {}).items():
        raw = dict(raw or {})
        cfg = raw.pop("config_dir", None)
        billing, prices = _billing(name, raw)
        out[name] = Profile(
            name=name,
            adapter=raw.pop("adapter", DEFAULT_ADAPTER),
            account=str(raw.pop("account", "") or ""),
            model=raw.pop("model", None),
            config_dir=Path(cfg).expanduser() if cfg else None,
            permission_wait=_permission_wait(name, raw),
            extra_args=_arg_list(name, raw, "extra_args"),
            unattended_args=_arg_list(name, raw, "unattended_args"),
            permission_prompts=_permission_prompts(name, raw),
            billing=billing,
            prices=prices,
        )
    _metered_dirs(out)
    _adapter_rules(out)
    declared = bool(out)
    if not declared:
        out.update(placeholder)
    default = data.get("default") or next(iter(out), DEFAULT)
    out.update(kept)
    if (declared or data.get("default")) and default not in out:
        raise ValueError(f"profiles.yml: default {default!r} is not a declared profile ({sorted(out)})")
    return out, default


def _from_logins(data: dict | None) -> dict[str, Profile]:
    """The host's logins as profiles by name (§4.9e *A record's profile*), each once, so a reader that walks every
    profile counts each login once: under its bare name, the name a launch writes on a record, or under its key
    (`<tool>:<name>`) where two tools' logins share that name, which only a file edited by hand holds, since nothing
    shiftlead writes makes one (TD-2232); none where the host is not switched. A `logins.yml` that
    does not read raises, as a `profiles.yml` that does not read does (`LoginError` is a `ValueError`): `data` is
    `logins.load`'s."""
    if data is None:
        return {}
    return {logins.profile_name(data, lk): _login_profile(lk, entry) for lk, entry in sorted(data["logins"].items())}


def _names(data: dict | None) -> set[str]:
    """Every bare name a login of any tool holds on this host, live or forgotten (a name is unique across tools,
    TD-2232); none where the host is not switched."""
    if data is None:
        return set()
    return {logins.split(lk)[1] for lk in (*data["logins"], *(data.get("forgotten") or {}))}


def _forgotten_default(path: Path | None) -> bool:
    """Whether the name `default` is a forgotten login's (any tool's) on the host `path`'s `profiles.yml` is on."""
    try:
        data = logins.load((path or profiles_file()).parent)
    except ValueError:
        return False
    return DEFAULT in {logins.split(lk)[1] for lk in (data or {}).get("forgotten") or {}}


def _login_profile(lk: str, entry: dict) -> Profile:
    """One login as the profile a launch and today's readers take: its tool as the adapter, its folder as the config
    directory, its account's key, its pin as the model, and its own billing, prices and arguments. A folder that is
    its tool's default home is no config directory (TD-2419): the launch then sets nothing, as the adapter's
    `home_env` and a profile with no `config_dir` do, so Claude Code reads `~/.claude.json` rather than the
    never-onboarded `~/.claude/.claude.json` that `CLAUDE_CONFIG_DIR=~/.claude` would make it read."""
    tool, name = logins.split(lk)
    folder = entry.get("folder")
    if folder and _default_home(tool, Path(str(folder))):
        folder = None
    billing = entry.get("billing") if entry.get("billing") in BILLINGS else "subscription"
    prices = entry.get("prices") if billing == "metered" and isinstance(entry.get("prices"), dict) else {}
    wait = entry.get("permission_wait")
    return Profile(
        name=name,
        adapter=tool,
        account=_bare_account(tool, logins.account_of(lk, entry)),
        model=str(entry["pin"]) if entry.get("pin") else None,
        config_dir=Path(str(folder)).expanduser() if folder else None,
        permission_wait=wait if _is_wait(wait) else DEFAULT_PERMISSION_WAIT,
        extra_args=_args(entry.get("extra_args")),
        unattended_args=_args(entry.get("unattended_args")),
        billing=str(billing),
        prices={str(k): float(v) for k, v in prices.items() if k in PRICE_KINDS and isinstance(v, int | float)},
    )


def _default_home(tool: str, folder: Path) -> bool:
    """Whether `folder` is `tool`'s default home, the one its launch uses with no variable set (`default_home` of
    the adapter, read against this process's environment); False for a tool with no registered adapter. The two are
    compared as `adapters.same_home` compares them, but by the real paths `paths.real` keeps, since every load of the
    logins asks (design §4.4 *Where a path really is, is kept for a minute*)."""
    from sessionorc import adapters  # an adapter imports this module: read at the call, never at import

    try:
        ad = adapters.get(tool)
    except KeyError:
        return False
    if getattr(ad, "own_home", None) is not None:
        return False  # it writes into its tool home, so a launch always names a config dir (`_adapter_rules`)
    default = getattr(ad, "default_home", None)
    if default is None:
        return False
    return paths.real(folder.expanduser()) == paths.real(Path(default(os.environ)).expanduser())


def _bare_account(tool: str, acct: str) -> str:
    """A login's account in the shape a profile of `profiles.yml` holds it, the name after the tool, so the
    `<adapter>:<account>` every reader composes is the account's own key (§4.2b *An account per key, unchanged*,
    TD-2239); a hand-written bare name is kept as written."""
    return acct.removeprefix(f"{tool}:")


def _args(value: object) -> list[str]:
    """A login's argument list as written; anything but a list (a hand edit) is none, never a string's characters."""
    return [str(a) for a in value] if isinstance(value, list) else []


def account_of(name: str | None, adapter: str, path: Path | None = None) -> str | None:
    """The account the profile `name` runs under (§4.2a, TD-122) — its `account`, else its name — asked
    of `adapter`, which answers only for a profile naming it (§6 *A reserve is the account's*, TD-1581):
    None for a profile of another adapter, an unknown one, or an unreadable file. `""` or None is the
    default profile."""
    try:
        prof = get(name or None, path)
    except (KeyError, ValueError, OSError, yaml.YAMLError):
        return None
    return (prof.account or prof.name) if prof.adapter == adapter else None


def for_adapter(adapter: str, path: Path | None = None) -> list[dict[str, str]]:
    """The profiles naming `adapter`, each `{name, account, billing}` (§4.3 `profiles()`, TD-1581): how
    the core, which reads no profile list, knows an account's profiles. An unreadable file lists none."""
    try:
        profiles, _ = load(path)
    except (ValueError, OSError, yaml.YAMLError):
        return []
    return [
        {"name": p.name, "account": p.account or p.name, "billing": p.billing}
        for p in profiles.values()
        if p.adapter == adapter
    ]


def get(name: str | None, path: Path | None = None) -> Profile:
    profiles, default = load(path)
    key = name or default
    try:
        return profiles[key]
    except KeyError:
        if not name and key == DEFAULT and _forgotten_default(path):
            raise KeyError(f"`{DEFAULT}` is a forgotten login's name: add its folder again, or name a login") from None
        raise KeyError(f"unknown profile {key!r}; known: {sorted(profiles)}") from None
