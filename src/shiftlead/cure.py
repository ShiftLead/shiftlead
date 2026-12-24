"""The cure of a *cannot run*, named in the same line (design §4.9d *A team that cannot run says why*, TD-2770).

`read` answers it as a plain dict, which `team_show` carries beside each reason: the page draws its presses from it
(`templates/cure.html`) and `words` is the line `ao` prints, with the verb in place of the press.

`{model, node, said, to_tools, logins, add, others}`: `node` the node the list was read on, None for this host; `said`
what stands in a cure's place, `to_tools` where the page links Tools beside it; `logins` each login of the list with a
cure of its own, `kind` one of `KINDS`; `add` `list` for an empty list, `model` where nothing in the list can be cured;
`others` the host's logins that offer the model and are not in the list.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from sessionorc import adapters, logins, teamstore
from shiftlead import flow3

KINDS = ("pin", "sign_in", "name_account", "no_tool", "absent", "allow")


def read(
    order: Iterable[str],
    model: str,
    on: teamstore.HostLogins,
    *,
    node: bool,
    elsewhere: Collection[str] = (),
) -> dict[str, Any]:
    """The cure of `order` offering `model` on no login of the host `on`, a node where `node`. `elsewhere` is, for a
    built-in set's list, which several hosts read, the logins another host holds: their absence here is no fault."""
    order = list(order)
    out: dict[str, Any] = {
        "model": model,
        "node": on.host if node else None,
        "said": None,
        "to_tools": False,
        "logins": [],
        "add": None,
        "others": [],
    }
    if not order:
        return {**out, "add": "list"}
    if not on.held:
        return {**out, "said": on.why, "to_tools": True}
    if node and any(teamstore.offers(on.rows.get(lk) or {}, model) for lk in order):
        return {**out, "said": f"the next report from {on.host} will lift it"}  # a mark newer than the report
    tools_said: set[str] = set()
    for lk in order:
        one = _login(lk, model, on, node, elsewhere)
        if one is None or (one["kind"] == "no_tool" and one["tool"] in tools_said):
            continue
        if one["kind"] == "no_tool":
            tools_said.add(one["tool"])
        out["logins"].append(one)
    out["others"] = [
        {"login": lk, "shown": _shown(lk, row), "why": teamstore.unusable(row)}
        for lk, row in on.rows.items()
        if lk not in order and teamstore.offers(row, model)
    ]
    if not out["logins"]:
        out["add"] = "model"
    return out


def _shown(lk: str, row: Mapping[str, Any]) -> str:
    return str(row.get("label") or logins.split(lk)[1])


def _login(
    lk: str, model: str, on: teamstore.HostLogins, node: bool, elsewhere: Collection[str]
) -> dict[str, Any] | None:
    """One login of the list with its own cure, or None where none of its own would offer the model."""
    tool = logins.split(lk)[0]
    families = flow3.tool_families(tool)
    row = on.rows.get(lk)
    if row is None:
        # a tool whose families are not known here may offer it; one known never to is no cure
        if lk in elsewhere or (families and model not in families):
            return None
        kind = "no_tool" if on.not_installed(tool) else "absent" if node else None
        return {"kind": kind, "login": lk, "shown": _shown(lk, {}), "tool": tool} if kind else None
    pin = row.get("pin") if row.get("pin") != model else None
    # its tool needs the person's OK (§4.3): named with that cure where the tool can offer the model, beside another
    needs_ok = bool(row.get("needs_ok")) and model in (*families, *(row.get("models") or ()))
    one = {
        "login": lk,
        "shown": _shown(lk, row),
        "tool": tool,
        "pin": pin,
        "version": row.get("version"),
        "host": row.get("host"),
        "allow": adapters.tool_label(tool) if needs_ok else None,
    }
    if model in (row.get("models") or ()):
        kind = "pin" if pin else None
    else:
        kind = {"not_signed_in": "sign_in", "name_account": "name_account"}.get(str(row.get("state")))
        if model not in families or _account_read(lk, row, on.rows):
            kind = None
    if kind is None:
        return {"kind": "allow", **one} if needs_ok else None
    return {"kind": kind, **one}


def _account_read(lk: str, row: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]]) -> bool:
    """Whether another login, signed in, is on this one's account: what the account offers is read through that one."""
    account = row.get("account")
    return bool(account) and any(
        k != lk and r.get("account") == account and r.get("state") not in ("not_signed_in", "name_account")
        for k, r in rows.items()
    )


def _verb(one: Mapping[str, Any], node: str | None) -> str:
    """One login's cure as `ao` says it, the login by its key."""
    lk, pin, at = one["login"], one.get("pin"), f" --host {node}" if node else ""
    clear = f'ao login set {lk} pin ""{at}'
    allow = ""
    if one.get("allow"):
        allow = f"on {one['allow']}, which needs your OK to run unattended: ao tools allow {one['tool']}"
    if one["kind"] == "allow":
        return f"{lk} is {allow}"
    if allow:  # it has another cure as well: the line names both
        return f"{_verb({**one, 'allow': None}, node)}, and it is {allow}"
    if one["kind"] == "pin":
        return f"{lk} is pinned to {pin}: {clear}"
    if one["kind"] == "no_tool":
        install = f"ao tools install {one['tool']}"
        if node:
            return f"{one['tool']} is not installed on {node}: {install} in its shell, then ao tools check{at}"
        return f"{one['tool']} is not installed here: {install}"
    if one["kind"] == "absent":
        name = logins.split(lk)[1]
        return f"{lk} is not on {node}: ao login add {one['tool']} --name {name}{at}"
    if one["kind"] == "sign_in":
        state, cure = "not signed in", f"ao login shell {lk}{f' inside {node}' if node else ''}"
    else:
        state, cure = "signed in, its account not named", f"ao login account {lk} <key or new name>{at}"
    return f"{lk} is {state} and pinned to {pin}: {cure}, and {clear}" if pin else f"{lk} is {state}: {cure}"


def words(cure: Mapping[str, Any] | None, team: str = "", order: Iterable[str] = ()) -> str:
    """The cure after its reason, as `ao team show`, `ao builtins show` and `ao org` print it; empty with none. `team`,
    with its list `order`, gives the verb that adds a login."""
    if not cure:
        return ""
    said = [cure["said"]] if cure.get("said") else [_verb(x, cure.get("node")) for x in cure.get("logins") or ()]
    if cure.get("add"):
        said.append("add a login" + (f" whose account offers {cure['model']}" if cure["add"] == "model" else ""))
    line = " — " + "; ".join(said) if said else ""
    for x in cure.get("others") or ():
        state = f" ({x['why']})" if x.get("why") else ""
        verb = f": ao team set {team} --logins {','.join([*order, x['login']])}" if team else ""
        line += f" · or add {x['login']}, which offers {cure['model']}{state}{verb}"
    return line
