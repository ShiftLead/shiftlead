"""The Tools page's login tree on a switched host (design §4.2b *The page*, TD-1974): each account and its logins
under it, *Not signed in*, and the logins whose account is to be named; before the switch-over, none of it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fixture_tools_tree import read

from shiftlead.ui import app as app_mod


def page(monkeypatch, got) -> str:
    from fastapi.testclient import TestClient

    async def call(method, **params):
        return got if method == "tools" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.get("/tools")
    assert r.status_code == 200
    return r.text


def section(text: str, start: str, end: str) -> str:
    return text[text.index(start) : text.index(end, text.index(start))]


def test_a_switched_host_draws_each_account_and_its_logins(monkeypatch):
    text = page(monkeypatch, read())
    claude = section(text, 'data-adapter="claude-code"', "</section>")
    acct = section(claude, 'data-account="claude-code:paul"', "Not signed in")
    assert ">paul<" in acct and "Ultra · subscription" in acct and "opus · sonnet · haiku" in acct
    # the label drawn and its ✎, the name under it; the folder from ~; the note in italics; the state's words
    assert re.search(
        r'>work laptop</span><button [^>]*data-tool-act="label"[^>]*>✎</button><div class="mono note">claude-paul<',
        acct,
    )
    assert "~/<wbr>.claude-paul<" in acct and "<i>conformance walks record here</i>" in acct
    assert 'state-signed_in">signed in<' in acct and 'state-limited">limited<' in acct
    assert "claude-heather" not in acct and "claude-new" not in acct
    unsigned = section(claude, "Not signed in", "Signed in, account not named")
    assert "claude-heather" in unsigned and 'state-not_signed_in">not signed in<' in unsigned
    naming = claude[claude.index("Signed in, account not named") :]
    assert "claude-new" in naming and "name its account" in naming
    gemini = section(text, 'data-adapter="gemini"', "</section>")
    # a label drawn with its key's name beside it; no plan recorded; a pin, a mismatch and both warnings
    assert re.search(r'>Paul&#39;s key</span><button [^>]*>✎</button> <span class="mono note">paul-google<', gemini)
    assert "plan not recorded by the tool · metered" in gemini and "<i>pinned: flash-lite</i>" in gemini
    assert 'state-sign_in_again">sign in again<' in gemini
    assert "these logins read different accounts" in gemini and "one key from the environment" in gemini
    assert "its billing is not what the tool records" in gemini
    assert "Not signed in" not in gemini and "found here, signed in" in gemini


def test_before_the_switch_over_no_account_or_login_is_drawn(monkeypatch):
    got = read()
    got["switched"] = False
    text = page(monkeypatch, got)
    assert 'data-adapter="claude-code"' in text
    assert "data-account=" not in text and "data-login=" not in text and "Not signed in" not in text


@pytest.mark.parametrize("folder,shown", [("/home/x", "~"), ("/home/x/.c", "~/.c"), ("/home/xy", "/home/xy")])
def test_a_folder_is_drawn_from_the_home(folder, shown):
    assert app_mod._shown_folder(folder, "/home/x") == shown


def test_each_login_draws_its_controls_by_its_state(monkeypatch):
    text = page(monkeypatch, read())
    rows = dict(re.findall(r'data-login="([\w:-]+)"(.*?)</details>', text, re.S))
    assert set(rows) == {"claude-code:claude-paul", "claude-code:claude-conformance", "claude-code:claude-heather",
                         "claude-code:claude-new", "gemini:gemini-paul"}  # fmt: skip
    for row in rows.values():  # ✎, and the ⋯ menu's three, on every login
        assert 'data-tool-act="label"' in row and "Open a shell here" in row and "Edit note" in row
        assert "Forget this login" in row and 'data-version="v"' in row
    assert ">Sign in<" in rows["claude-code:claude-heather"] and "Sign in again" in rows["gemini:gemini-paul"]
    assert ">Sign in<" not in rows["claude-code:claude-paul"] and "Sign in again" not in rows["claude-code:claude-paul"]
    named = [k for k, row in rows.items() if "Name its account" in row]
    assert sorted(named) == ["claude-code:claude-new", "gemini:gemini-paul"]  # to be named, and the mismatch
    # an account's ✎ carries its key and version
    assert re.search(
        r'data-account="claude-code:paul" data-version="a" data-label="">.*?data-tool-act="label"', text, re.S
    )


def test_before_the_switch_over_no_login_control_is_drawn(monkeypatch):
    got = read()
    got["switched"] = False
    text = page(monkeypatch, got)
    assert "Forget this login" not in text and "Name its account" not in text and "toolpen" not in text


@pytest.mark.parametrize(
    "path,body,method,params",
    [
        ("/api/tools/login/label", {"login": "claude-code:claude-paul", "label": "x", "version": "v"}, "login_label",
         {"login": "claude-code:claude-paul", "label": "x", "version": "v"}),
        ("/api/tools/login/label", {"login": "claude-code:claude-paul", "label": "", "version": "v"}, "login_label",
         {"login": "claude-code:claude-paul", "label": None, "version": "v"}),
        ("/api/tools/login/note", {"login": "gemini:g", "text": "a line", "version": "v"}, "login_note",
         {"login": "gemini:g", "text": "a line", "version": "v"}),
        ("/api/tools/login/account", {"login": "gemini:g", "account": "paul", "version": "v"}, "login_account",
         {"login": "gemini:g", "account": "paul", "version": "v"}),
        ("/api/tools/login/forget", {"login": "gemini:g", "version": "v"}, "login_forget",
         {"login": "gemini:g", "version": "v"}),
        ("/api/tools/login/shell", {"login": "gemini:g"}, "login_shell", {"login": "gemini:g"}),
        ("/api/tools/account/label", {"key": "gemini:paul", "label": "k", "version": "b"}, "account_label",
         {"key": "gemini:paul", "label": "k", "version": "b"}),
    ],
)  # fmt: skip
def test_each_control_calls_its_verb(monkeypatch, path, body, method, params):
    from fastapi.testclient import TestClient

    calls = []

    async def call(m, **p):
        calls.append((m, p))
        return {"ok": True}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.post(path, json=body)
    assert r.status_code == 200 and [x for x in calls if x[0] == method] == [(method, params)]


def test_a_refusal_and_an_unknown_control(monkeypatch):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    async def call(m, **p):
        raise HTTPException(400, "claude-paul changed since this page read it — reload")

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.post("/api/tools/login/forget", json={"login": "claude-paul", "version": "v"})
        assert r.status_code == 400 and "changed since this page read it" in r.json()["detail"]
        assert c.post("/api/tools/login/explode", json={}).status_code == 404


def test_a_logins_settings_form_is_filled_from_the_read(monkeypatch):
    text = page(monkeypatch, read())
    row = section(text, 'data-login="claude-code:claude-paul"', "</form>")
    assert 'data-tool-act="settings"' in row and 'data-billing="subscription"' in row
    assert "<option selected>subscription</option>" in row
    assert 'name="extra_args" value="[&#34;--verbose&#34;]"' in row and 'name="permission_wait" value="30"' in row
    # the pin's choices are its account's families
    pins = r'name="pin".*?<option value="">none</option><option>opus</option><option>sonnet</option>'
    assert re.search(pins, row, re.S)
    gem = section(text, 'data-login="gemini:gemini-paul"', "</form>")
    assert "<option selected>flash-lite</option>" in gem  # the pin set


def test_add_login_on_each_card_and_add_on_a_found_row(monkeypatch):
    text = page(monkeypatch, read())
    assert text.count('class="btn sm link tooladd"') == 2  # one + Add login a tool's heading
    assert 'class="tooladdform toolpanel" data-tool="gemini" hidden' in text
    gemini = section(text, 'data-adapter="gemini"', "</section>")
    assert re.search(r'class="btn sm link tooladdfound" type="button" data-tool="gemini" data-path="[^"]+"', gemini)
    assert 'data-billing=""' in gemini  # no reading: nothing chosen
    # + Add login's form chooses a billing, not set first
    form = section(gemini, 'class="tooladdform', "</form>")
    assert re.search(r'name="billing".*?<option value="">not set</option><option>subscription</option>', form, re.S)
    got = read()
    got["tools"][1]["found"][0]["billing"] = "subscription"
    gemini = section(page(monkeypatch, got), 'data-adapter="gemini"', "</section>")
    assert 'data-billing="subscription"' in gemini  # identity's reading, offered by the found row's Add
    got["tools"][1]["found"][0]["billing"] = "metered"
    gemini = section(page(monkeypatch, got), 'data-adapter="gemini"', "</section>")
    assert 'data-billing=""' in gemini  # a default home takes no metered login (§4.2a): not offered
    got = read()
    got["switched"] = False
    text = page(monkeypatch, got)
    assert "+ Add login" not in text and "tooladdfound" not in text  # before the switch-over, neither


@pytest.mark.parametrize(
    "changes,billing,order",
    [
        ({"prices": '{"input": 3}', "billing": "metered"}, "subscription", ["billing", "prices"]),
        ({"prices": "", "billing": "subscription"}, "metered", ["prices", "billing"]),
        ({"prices": "", "billing": ""}, "metered", ["prices", "billing"]),
        ({"pin": "opus", "extra_args": '["--x"]', "permission_wait": "30"}, None,
         ["extra_args", "permission_wait", "pin"]),
    ],
)  # fmt: skip
def test_settings_are_written_in_an_order_no_write_refuses(changes, billing, order):
    got = app_mod.settings_writes(changes, billing)
    assert [k for k, _ in got] == order
    vals = dict(got)
    assert vals.get("prices") in (None, {"input": 3}) and vals.get("permission_wait", 30) == 30
    assert vals.get("extra_args", ["--x"]) == ["--x"]


def test_a_setting_that_is_not_one_or_not_a_value_is_refused():
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="not a login's setting"):
        app_mod.settings_writes({"colour": "red"}, None)
    with pytest.raises(HTTPException, match="does not read as a value"):
        app_mod.settings_writes({"prices": "{input: [1"}, None)


def test_settings_send_the_version_once_and_stop_at_the_first_refusal(monkeypatch):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    calls = []

    async def call(m, **p):
        if m == "login_set":
            calls.append(p)
            if p["key"] == "permission_wait":
                raise HTTPException(400, "permission_wait is a number of seconds, not 'x'")
        return {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    body = {"login": "claude-code:claude-paul", "version": "v", "billing": "subscription",
            "changes": {"extra_args": '["--a"]', "permission_wait": "x", "pin": "opus"}}  # fmt: skip
    with TestClient(app_mod.create_app()) as c:
        r = c.post("/api/tools/login/settings", json=body)
        assert r.status_code == 400 and r.json()["detail"].endswith("(extra_args saved)")
        assert [(p["key"], p["version"]) for p in calls] == [("extra_args", "v"), ("permission_wait", None)]
        calls.clear()
        body["changes"] = {"pin": "opus"}
        assert c.post("/api/tools/login/settings", json=body).json() == {"saved": ["pin"]}
        assert calls == [{"login": "claude-code:claude-paul", "key": "pin", "value": "opus", "version": "v"}]


def test_add_sends_its_fields_empty_ones_as_none(monkeypatch):
    from fastapi.testclient import TestClient

    calls = []

    async def call(m, **p):
        calls.append((m, p))
        return {"change": "added"}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        c.post("/api/tools/add", json={"tool": "gemini", "name": " work ", "path": "", "account": ""})
        c.post("/api/tools/add", json={"tool": "gemini", "path": "/home/x", "name": ""})
    adds = [p for m, p in calls if m == "login_add"]
    assert adds == [
        {"tool": "gemini", "name": "work", "path": None, "account": None},
        {"tool": "gemini", "name": None, "path": "/home/x", "account": None},
    ]


def test_no_tools_control_is_one_the_page_wide_handler_sends_as_a_sessions_action(monkeypatch):
    """The page-wide click handler sends every `[data-act]` press as a session's action: a Tools control carries
    `data-tool-act`, so a press is its own verb alone (TD-1974, found by slice 8's UI check)."""
    text = page(monkeypatch, read())
    assert "data-tool-act=" in text and "data-act=" not in section(
        text, 'id="toolspage"', "</main>" if "</main>" in text else "</body>"
    )


def test_prices_offer_the_settings_pages_weights_for_the_accounts_families(monkeypatch):
    from fastapi.testclient import TestClient

    weights = {
        "as_of": "2026-10-17",
        "claude-opus-5-5": {"input": 4, "output": 20},
        "claude-sonnet": {"input": 2, "output": 10},
        "gemini-2.5-flash-lite": {"input": 0.1},
    }

    async def call(method, **params):
        return read() if method == "tools" else {"spend": {"weights": weights}} if method == "settings" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/tools").text
    row = section(text, 'data-login="claude-code:claude-paul"', "</form>")
    assert 'list="fills-claude-code.claude-paul"' in row
    fills = section(row, '<datalist id="fills-claude-code.claude-paul">', "</datalist>")
    # its account offers opus, sonnet and haiku: their weights, and no Gemini model nor the date
    assert 'label="claude-opus-5-5"' in fills and 'label="claude-sonnet"' in fills
    assert "gemini" not in fills and "as_of" not in fills
    assert 'value="{&#34;input&#34;: 4, &#34;output&#34;: 20}"' in fills
    gem = section(section(text, 'data-login="gemini:gemini-paul"', "</form>"), "<datalist", "</datalist>")
    assert 'label="gemini-2.5-flash-lite"' in gem and "claude" not in gem  # a family with a dash in it


def test_a_weight_matches_a_family_as_a_word_and_none_read_or_matched_offers_none():
    w = {"as_of": "x", "claude-opus-5": {"input": 5}, "claude-sonnet-4": {"input": 3}, "bad": 1}
    assert [f["model"] for f in app_mod.price_fills(w, ["opus"])] == ["claude-opus-5"]
    assert [f["model"] for f in app_mod.price_fills(w, ["sonnet-4"])] == ["claude-sonnet-4"]
    assert app_mod.price_fills(w, ["op"]) == []  # no weight for its models: no fill-in, never another model's
    assert app_mod.price_fills(w, []) == []  # no families read: none
    assert app_mod.price_fills({}, ["opus"]) == []


def test_a_settings_read_refused_draws_no_fill_in(monkeypatch):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    async def call(method, **params):
        if method == "settings":
            raise HTTPException(400, "unknown method settings")  # an older agent
        return read() if method == "tools" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.get("/tools")
    assert r.status_code == 200 and 'data-login="claude-code:claude-paul"' in r.text
    assert "<datalist" not in r.text and 'name="prices"' in r.text


def _add(monkeypatch, body, refuse=(), shell=False):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    calls = []

    async def call(m, **p):
        if m.startswith(("login_", "set_settings")):
            calls.append((m, p))
        if m in refuse:
            raise HTTPException(400, "no such thing")
        got = {"change": "added", "login": "gemini:work", "account": "gemini:work"}
        return {**got, "shell": {"id": "ao--tools-gemini-work"}} if shell else got

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        r = c.post("/api/tools/add", json={"tool": "gemini", "name": "work", **body})
    return r, calls


PRICES = '{"input": 4, "output": 20}'


def test_add_sends_the_billing_and_prices_with_the_add_and_the_amount_as_the_accounts_reserve(monkeypatch):
    """TD-3822: the shell's sign-in follows the billing, so it goes with the add; the amount is a reserve after it."""
    r, calls = _add(monkeypatch, {"billing": "metered", "prices": PRICES, "amount": "20", "window": "month"})
    assert r.status_code == 200 and [m for m, _ in calls] == ["login_add", "set_settings"]
    assert calls[0][1]["billing"] == "metered" and calls[0][1]["prices"] == {"input": 4, "output": 20}
    assert calls[1][1] == {"account": "gemini:work", "reserves": {"month": "$20"}}
    r, calls = _add(monkeypatch, {"billing": ""})  # not set: no billing is sent
    assert [m for m, _ in calls] == ["login_add"] and "billing" not in calls[0][1]


def test_add_on_a_node_sets_the_billing_after_the_add(monkeypatch):
    r, calls = _add(monkeypatch, {"billing": "metered", "host": "n1"})
    assert [m for m, _ in calls] == ["login_add", "login_set"] and "billing" not in calls[0][1]
    sent = {k: v for k, v in calls[1][1].items() if k != "_timeout"}
    assert sent == {"login": "gemini:work", "key": "billing", "value": "metered", "host": "n1"}
    r, _ = _add(monkeypatch, {"billing": "metered", "host": "n1"}, refuse=("login_set",))
    assert r.status_code == 400
    assert r.json()["detail"] == "gemini:work was added, but its billing was not set: no such thing"


@pytest.mark.parametrize(
    "body,words",
    [
        ({"billing": "subscription", "amount": "20", "window": "month"}, "choose metered billing"),
        ({"billing": "metered", "amount": "20", "window": "month"}, "needs prices"),
        ({"billing": "metered", "amount": "30%", "window": "month"}, "an amount is"),
        ({"billing": "metered", "prices": PRICES, "amount": "0", "window": "month"}, "more than nothing"),
        ({"billing": "metered", "prices": PRICES, "amount": "$abc", "window": "month"}, "an amount is"),
        ({"billing": "metered", "prices": PRICES, "amount": "20", "window": "month", "host": "n1"}, "keep back"),
        ({"billing": "metered", "prices": PRICES, "amount": "20", "window": "year"}, "day, week, month"),
    ],
)
def test_add_refuses_what_a_metered_login_cannot_keep_before_it_adds_anything(monkeypatch, body, words):
    r, calls = _add(monkeypatch, body)
    assert r.status_code == 400 and words in r.json()["detail"] and not calls


def test_an_amount_refused_after_the_shell_opened_is_carried_so_the_page_still_goes_to_its_focus(monkeypatch):
    body = {"billing": "metered", "prices": PRICES, "amount": "$20", "window": "month"}
    r, _ = _add(monkeypatch, body, refuse=("set_settings",), shell=True)
    assert r.status_code == 200 and r.json()["shell"] == {"id": "ao--tools-gemini-work"}
    assert r.json()["billing_error"] == "gemini:work was added, but its amount was not set: no such thing"


def test_a_metered_account_links_its_vendors_credit_page_where_the_adapter_names_one(monkeypatch):
    got = read()
    acct = next(a for c in got["tools"] if c["adapter"] == "gemini" for a in c["accounts"])
    assert acct["billing"] == "metered" and "remaining credit" not in page(monkeypatch, got)
    acct["credit_url"] = "https://vendor.example/billing"
    text = page(monkeypatch, got)
    assert text.count("remaining credit ↗") == 1 and 'href="https://vendor.example/billing"' in text


def test_the_shells_line_is_read_again_by_its_own_route(monkeypatch):
    from fastapi.testclient import TestClient

    card = {"adapter": "claude-code", "label": "Claude Code", "logins": [{"name": "work", "state": "signed_in"}]}

    async def call(m, **p):
        return {"tools": [card]} if m == "tools" else {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    with TestClient(app_mod.create_app()) as c:
        assert c.get("/api/tools/shell/ao--tools-claude-code-work").json()["done"] is True
        assert c.get("/api/tools/shell/ao-repo-x").json() == {}


def test_a_login_shells_line_says_what_to_press_then_that_it_worked():
    def line(sid="ao--tools-claude-code-work", **lg):
        card = {"adapter": "claude-code", "label": "Claude Code", "logins": [{"name": "work", **lg}]}
        return app_mod.tools_shell_line({"tools": [card]}, sid)

    bare = line(state="not_signed_in")  # no billing: the tool itself is typed, and prints no link
    assert "/login" in bare["said"] and "link" not in bare["said"]
    before = line(state="not_signed_in", settings={"billing": "metered"})
    assert "Press Enter" in before["said"] and not before["signed"] and not before["done"]
    assert line(state="sign_in_again")["signed"] is False
    after = line(state="signed_in")
    assert after["signed"] and after["done"] and "nothing more to do" in after["said"]
    named = line(state="name_account")
    assert named["signed"] and not named["done"] and "name the account" in named["said"]
    assert line(state="signed_in", mismatch=True)["done"] is False
    # an install shell, another login's and a session that is no tools shell have none
    for sid in ("ao--tools-install-claude-code", "ao--tools-claude-code-other", "ao-repo-x"):
        assert line(sid, state="signed_in") is None


def test_a_login_row_carries_its_ended_records_for_forgets_confirm(monkeypatch):
    """TD-2288, design §4.5a *Tools page: a login* ⋯: the row carries the read's `ended_records`, which Forget's
    confirm reads; a row with none (an older host's read) carries 0."""
    got = read()
    rows = got["tools"][0]["logins"]
    rows[0]["ended_records"] = 3
    text = page(monkeypatch, got)
    assert f'data-login="claude-code:{rows[0]["name"]}"' in text
    row = section(text, f'data-login="claude-code:{rows[0]["name"]}"', ">")
    assert 'data-ended="3"' in row
    other = section(text, f'data-login="claude-code:{rows[1]["name"]}"', ">")
    assert 'data-ended="0"' in other
    js = (Path(app_mod.__file__).parent / "static" / "app.js").read_text()
    assert "they read nothing until its folder is added again" in js
