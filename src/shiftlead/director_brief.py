"""Brief me (design §4.9b *Brief me*, §4.7 `ao director brief`, §4.5a the Director card, TD-1938): the person's own
interactive session about what the director watches, in a directory of its own, started on the person's press. This
composes its brief — the package's `brief_me.md`, filled with the director's brief and preferences, as the seat's own
fill reads them — for the host agent's `director_brief`, which starts it, refusing every session.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sessionorc import brief as brief_mod
from shiftlead import org as orgmod
from shiftlead import teams

TEMPLATE = Path(__file__).resolve().parent / "briefs" / "brief_me.md"
DIRECTOR_SLOT = "{director_brief}"


def spec(org: orgmod.Org) -> dict[str, Any]:
    """`{prompt, prompt_from, launch}` for the Brief me session: `brief_me.md` with the director's brief in
    `{director_brief}` — the file `director.brief` names, else the package's `director.md` — whose `{org}`,
    `{preferences}` and `{my_preferences}` are then filled as the seat's are (`teams.director_create`); `launch` is that
    create's tool and profile, or its logins and model, which the host agent uses only where no seat record is there
    yet. Raises `teams.TeamError` where `org.yml` defines no director or a brief cannot be read."""
    create = teams.director_create(org)
    if create is None:
        raise teams.TeamError("org.yml defines no director: Brief me talks about what the director watches (§4.9b)")
    seat = create["prompt_from"]
    prompt_from = {
        "base": str(TEMPLATE),
        "slots": {DIRECTOR_SLOT: {"file": seat["base"]}, **seat["slots"]},
    }
    try:
        prompt = brief_mod.fill(prompt_from, merged=False)[0]
    except brief_mod.Unreadable as e:
        raise teams.TeamError(f"Brief me: its brief cannot be read ({e})") from None
    # the launch the seat's own create names, for the host agent where no seat record is there yet (§4.9b *Brief me*)
    launch = {k: create[k] for k in ("adapter", "profile", "login_list", "seat_model") if create.get(k)}
    return {"prompt": prompt, "prompt_from": prompt_from, "launch": launch}
