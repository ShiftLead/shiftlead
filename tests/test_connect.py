"""`ao connect` and `ao doctor`'s **route** line (design §4.7, §4.5b, TD-648): each check's *lacking* line
against a faked `tailscale`, each port's state read by asking it, the write–serve–probe order and its
undo, and `off` turning off only its own handler."""

from __future__ import annotations

import json

import pytest

from shiftlead import connect

pytestmark = pytest.mark.unit

DNS = "home.tail1234.ts.net"
STATUS = {
    "BackendState": "Running",
    "CertDomains": [DNS],
    "Self": {"DNSName": DNS + ".", "UserID": 7, "Tags": None},
    "User": {"7": {"LoginName": "paul@example.com"}},
}


def _serve(target: str | None = None, funnel: bool = False) -> dict:
    out: dict = {}
    if target:
        out = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": target}}}}}
    if funnel:
        out["AllowFunnel"] = {f"{DNS}:443": True}
    return out


class Tailscale:
    """A faked `tailscale`: `status` and `serve status` from the given readings, every command recorded."""

    def __init__(self, status=None, serve=None, serve_err: str = ""):
        self.status = STATUS if status is None else status
        self.serve = {} if serve is None else serve
        self.serve_err = serve_err
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        if argv[:3] == ["tailscale", "status", "--json"]:
            return (0, json.dumps(self.status), "") if self.status != "down" else (1, "", "not logged in")
        if argv[:4] == ["tailscale", "serve", "status", "--json"]:
            return (1, "", self.serve_err) if self.serve_err else (0, json.dumps(self.serve), "")
        if argv[:2] == ["tailscale", "serve"]:
            if "--bg" in argv:
                self.serve = _serve(argv[-1])
            elif argv[-1] == "off":
                self.serve = {}
            return 0, "", ""
        if argv[0] == "ss":
            return 0, 'LISTEN 0 5 127.0.0.1:8766 0.0.0.0:* users:(("python3",pid=4121,fd=3))\n', ""
        return 127, "", "unknown"

    def ran(self, *head: str) -> list[list[str]]:
        return [c for c in self.calls if c[: len(head)] == list(head)]


def _ask(plain="ui", route="ui", route_listener="route", refused="3 2026-10-14T09:12:00Z"):
    def ask(port: int) -> dict:
        state, listener = (plain, "plain") if port == 8765 else (route, route_listener)
        return {
            "port": port,
            "state": state,
            "status": None if state == "down" else 200,
            "listener": listener if state == "ui" else None,
            "refused": refused if state == "ui" else None,
        }

    return ask


def _check(ts, allow=(), linux=True):
    return connect.tailscale(list(allow), 8766, 8765, ts, linux=linux, which=lambda _: "/usr/bin/tailscale")


@pytest.mark.parametrize(
    "ts, says",
    [
        (Tailscale(status="down"), "not logged in: run `tailscale up`"),
        (Tailscale(serve_err="access denied"), "sudo tailscale set --operator=$USER"),
        (Tailscale(status={**STATUS, "CertDomains": None}), "HTTPS is off for the tailnet"),
        (Tailscale(status={**STATUS, "Self": {**STATUS["Self"], "Tags": ["tag:server"]}}), "tagged: name your login"),
        (Tailscale(serve=_serve("http://127.0.0.1:3000")), "already served (http://127.0.0.1:3000)"),
        (Tailscale(serve=_serve("http://127.0.0.1:8765")), "`tailscale serve --https=443 off` first"),
        (Tailscale(serve=_serve(funnel=True)), "Funnel would put the UI on the internet"),
    ],
)
def test_each_check_names_the_step_it_cannot_take(ts, says):
    with pytest.raises(connect.Lacking, match=__import__("re").escape(says)):
        _check(ts)
    assert not ts.ran("tailscale", "serve", "--bg")  # nothing is set up past a lack


def test_not_installed_names_the_install_page():
    with pytest.raises(connect.Lacking, match="tailscale.com/download"):
        connect.tailscale([], 8766, 8765, Tailscale(), which=lambda _: None)


def test_the_owner_is_allowed_unless_allow_names_others_and_a_tagged_home_takes_allow():
    assert _check(Tailscale()) == {"url": f"https://{DNS}", "allow": ["paul@example.com"], "ours": False}
    assert _check(Tailscale(), allow=["me@x.org"])["allow"] == ["me@x.org"]
    tagged = Tailscale(status={**STATUS, "Self": {**STATUS["Self"], "Tags": ["tag:server"]}})
    assert _check(tagged, allow=["me@x.org"])["allow"] == ["me@x.org"]
    assert _check(Tailscale(serve=_serve("http://127.0.0.1:8766")))["ours"] is True  # already this route's


def test_each_port_is_read_by_asking_it():
    with pytest.raises(connect.Lacking, match=r"the UI is not running \(`ao service install`\)"):
        connect.ports(8765, 8766, _ask(plain="down"), Tailscale())
    with pytest.raises(connect.Lacking, match="port 8766 not bound: held by pid 4121 \\(python3\\)"):
        connect.ports(8765, 8766, _ask(route="other"), Tailscale())
    with pytest.raises(connect.Lacking, match="port 8766 not bound: the UI runs no route listener"):
        connect.ports(8765, 8766, _ask(route="down"), Tailscale())
    assert connect.ports(8765, 8766, _ask(), Tailscale())["route"]["listener"] == "route"


class Reach:
    def __init__(self, before=None):
        self.held, self.writes = before, []

    def __call__(self, reach):
        before, self.held = self.held, reach
        self.writes.append(reach)
        return {"reach": reach, "before": before}


def test_connect_writes_then_serves_then_probes():
    ts, reach, said = Tailscale(), Reach(), []
    got = connect.connect_tailscale(
        [],
        8766,
        8765,
        reach,
        run=ts,
        ask=_ask(),
        fetch=lambda u: {"status": 200, "listener": "route"},
        sleep=lambda s: None,
        say=said.append,
        which=lambda _: "x",
    )
    assert got["url"] == f"https://{DNS}" and got["added"] is True
    assert reach.held == {"route": "tailscale", "url": f"https://{DNS}", "allow": ["paul@example.com"]}
    assert ts.ran("tailscale", "serve", "--bg") == [
        ["tailscale", "serve", "--bg", "--https=443", "http://127.0.0.1:8766"]
    ]


class Clock:
    """A faked clock: each sleep moves it on by the sleep, each fetch by `fetch_takes` (a handshake that
    times out takes its whole budget)."""

    def __init__(self, fetch_takes: float = connect.PROBE_WAIT):
        self.now, self.fetch_takes, self.fetches = 0.0, fetch_takes, 0

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += s

    def fetch(self, answers):
        """A fetch giving each of `answers` in turn, the last for ever after."""

        def got(url):
            self.now += self.fetch_takes
            self.fetches += 1
            return answers[min(self.fetches, len(answers)) - 1]

        return got


def test_a_failed_probe_restores_the_setting_and_turns_off_only_what_it_added():
    before = {"route": "tailscale", "url": "https://old.ts.net", "allow": ["p@x.org"]}
    for status, listener, says in (
        (200, "plain", "the plain port"),
        (421, "route", "rewrote Host"),
        (None, None, "did not answer in 3 minutes"),
    ):
        ts, reach, clock = Tailscale(), Reach(before), Clock()
        with pytest.raises(connect.Lacking, match=says):
            connect.connect_tailscale(
                [],
                8766,
                8765,
                reach,
                run=ts,
                ask=_ask(),
                fetch=lambda u, s=status, li=listener: {"status": s, "listener": li},
                sleep=clock.sleep,
                clock=clock,
                say=lambda line: None,
                which=lambda _: "x",
            )
        assert reach.held == before and ts.ran("tailscale", "serve", "--https=443", "off")
    # a handler already this route's is not this run's: a failed probe leaves it
    ts, reach = Tailscale(serve=_serve("http://127.0.0.1:8766")), Reach()
    with pytest.raises(connect.Lacking, match="the setting restored$"):
        connect.connect_tailscale(
            [],
            8766,
            8765,
            reach,
            run=ts,
            ask=_ask(),
            fetch=lambda u: {"status": 403, "listener": "plain"},
            sleep=lambda s: None,
            say=lambda line: None,
            which=lambda _: "x",
        )
    assert reach.held is None and not ts.ran("tailscale", "serve", "--https=443", "off")


def test_off_removes_the_setting_and_only_its_own_serve():
    tailscale = {"route": "tailscale", "url": f"https://{DNS}", "allow": ["p@x.org"]}
    ts, reach = Tailscale(serve=_serve("http://127.0.0.1:8766")), Reach(tailscale)
    done = connect.off(tailscale, 8766, reach, run=ts)
    assert reach.held is None and ts.ran("tailscale", "serve", "--https=443", "off") and len(done) == 2
    ts, reach = Tailscale(serve=_serve("http://127.0.0.1:3000")), Reach(tailscale)  # another serve: left
    connect.off(tailscale, 8766, reach, run=ts)
    assert reach.held is None and not ts.ran("tailscale", "serve", "--https=443", "off")
    assert not any("reset" in c for call in ts.calls for c in call)


def test_the_doctors_route_line():
    tailscale = {"route": "tailscale", "url": f"https://{DNS}", "allow": ["paul@example.com"]}
    ours = Tailscale(serve=_serve("http://127.0.0.1:8766"))
    (row,) = connect.route_line(tailscale, ask=_ask(), run=ours)
    assert row["verdict"] == "ok" and row["text"].startswith(
        f"route — tailscale, https://{DNS}, allows paul@example.com"
    )
    assert " · 3 refused since " in row["text"]
    (row,) = connect.route_line(None, ask=_ask(refused="0 2026-10-14T09:12:00Z"), run=ours)
    assert row["verdict"] == "warning" and row["text"] == (
        "route — none set; the UI is reached over `ssh -L` (`ao connect tailscale`)"
    )
    (row,) = connect.route_line(tailscale, ask=_ask(), run=Tailscale())
    assert row["verdict"] == "lacking" and "no longer points at the route port" in row["text"]
    (row,) = connect.route_line(tailscale, ask=_ask(route="other"), run=ours)
    assert row["verdict"] == "lacking" and "port 8766 not bound: held by pid 4121 (python3)" in row["text"]
    (row,) = connect.route_line(tailscale, ask=_ask(plain="down"), run=ours)
    assert row["text"] == "route — the UI is not running (`ao service install`)"
    (row,) = connect.route_line(tailscale, node=True)
    assert row["verdict"] == "home only"


def test_a_probe_reads_the_listener_mark():
    assert connect.probe("https://h", lambda u: {"status": 403, "listener": "route"}) is None  # marked: reached
    assert "plain port" in connect.probe("https://h", lambda u: {"status": 403, "listener": "plain"})
    assert "not the UI" in connect.probe("https://h", lambda u: {"status": 200, "listener": None})


def test_a_probe_waits_out_a_first_certificate_and_judges_any_answer_at_once():
    """TD-672: the first `tailscale serve` on a tailnet name fetches its certificate, and the handshake
    times out until it has one — about a minute live. A fetch nothing answered is tried again up to
    `PROBE_BOUND`, said once; an answer, even the wrong one, is judged on the spot."""
    timeout = {"status": None, "why": "_ssl.c:1012: The handshake operation timed out"}
    clock, said = Clock(), []
    fetch = clock.fetch([timeout] * 3 + [{"status": 403, "listener": "route"}])
    assert connect.probe("https://h", fetch, sleep=clock.sleep, clock=clock, say=said.append) is None
    assert clock.fetches == 4 and clock.now < connect.PROBE_BOUND
    assert len(said) == 1 and "the first HTTPS certificate can take a minute or two" in said[0]
    assert "handshake operation timed out" in said[0]
    clock = Clock()  # never answers: fails at the bound, naming the last reason
    why = connect.probe("https://h", clock.fetch([timeout]), sleep=clock.sleep, clock=clock)
    assert why == "https://h did not answer in 3 minutes (_ssl.c:1012: The handshake operation timed out)"
    assert (
        connect.PROBE_BOUND - connect.PROBE_WAIT - connect.PROBE_EVERY
        < clock.now
        <= connect.PROBE_BOUND + connect.PROBE_WAIT
    )
    # the plain port, or a 421, after a timeout: failed at once, no more tries
    for wrong, says in (
        ({"status": 200, "listener": "plain"}, "plain port"),
        ({"status": 421, "listener": "route"}, "421"),
    ):
        clock = Clock()
        assert says in connect.probe("https://h", clock.fetch([timeout, wrong]), sleep=clock.sleep, clock=clock)
        assert clock.fetches == 2


def test_connect_waits_out_a_first_certificate():
    """TD-672's *Done when*, against a faked provider: the handler added, the first fetches time out
    while the certificate is fetched, then the route answers — `ao connect` succeeds on its first run
    and keeps what it wrote."""
    ts, reach, clock, said = Tailscale(), Reach(), Clock(), []
    timeout = {"status": None, "why": "The handshake operation timed out"}
    got = connect.connect_tailscale(
        [],
        8766,
        8765,
        reach,
        run=ts,
        ask=_ask(),
        fetch=clock.fetch([timeout, timeout, {"status": 200, "listener": "route"}]),
        sleep=clock.sleep,
        clock=clock,
        say=said.append,
        which=lambda _: "x",
    )
    assert got["added"] is True and reach.held["url"] == f"https://{DNS}"
    assert ts.serve and not ts.ran("tailscale", "serve", "--https=443", "off")
    assert any("first HTTPS certificate" in line for line in said)


def _connect(ts, reach, fetch=lambda u: {"status": 403, "listener": "plain"}, **kw):
    return connect.connect_tailscale(
        [],
        8766,
        8765,
        reach,
        run=ts,
        ask=_ask(),
        fetch=fetch,
        sleep=kw.pop("sleep", lambda s: None),
        say=lambda line: None,
        which=lambda _: "x",
        **kw,
    )


def test_a_restore_the_rpc_refuses_still_turns_off_the_handler():
    """Review of #1720: the handler goes first, so a hand-written `reach:` that `set_reach` refuses to
    restore leaves no handler up, and the line names what to fix by hand."""
    ts, writes = Tailscale(), []

    def reach(r):
        writes.append(r)
        if r == {"route": "tailscale", "url": "http://old"}:
            raise RuntimeError("reach.url is an https:// address")
        return {"reach": r, "before": {"route": "tailscale", "url": "http://old"}}

    with pytest.raises(connect.Lacking, match="could not be restored .* and the handler it added turned off"):
        _connect(ts, reach)
    assert ts.serve == {}  # turned off


def test_an_interrupt_mid_way_is_undone_and_goes_on_up():
    ts, reach = Tailscale(), Reach()

    def interrupted(_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _connect(ts, reach, sleep=interrupted)
    assert reach.held is None and ts.serve == {}


def test_a_refused_serve_names_the_operator_line_and_is_undone():
    class Denied(Tailscale):
        def __call__(self, argv):
            if "--bg" in argv:
                self.calls.append(argv)
                return 1, "", "Access denied: serve config denied"
            return super().__call__(argv)

    ts, reach = Denied(), Reach()
    with pytest.raises(connect.Lacking, match=r"sudo tailscale set --operator=\$USER.* the setting restored$"):
        _connect(ts, reach)
    assert reach.held is None and not ts.ran("tailscale", "serve", "--https=443", "off")


def test_a_port_that_answers_not_in_http_is_another_process():
    import socket
    import threading

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def garbage():
        conn, _ = srv.accept()
        conn.recv(1024)
        conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")
        conn.close()

    t = threading.Thread(target=garbage, daemon=True)
    t.start()
    try:
        assert connect.ask_port(port, timeout=3)["state"] == "other"
    finally:
        t.join(3)
        srv.close()


def test_the_command_refuses_a_session_a_node_and_cloudflare_before_any_provider_command(monkeypatch, capsys):
    from shiftlead import cli

    ran = []
    monkeypatch.setattr(connect, "run", lambda argv, timeout=30.0: ran.append(argv) or (0, "", ""))
    monkeypatch.setenv("SHIFTLEAD_SESSION", "ao-x-worker")
    assert cli.main(["connect", "tailscale"]) == 1
    assert "a person's own, refused to a session" in capsys.readouterr().err
    monkeypatch.delenv("SHIFTLEAD_SESSION")
    monkeypatch.setattr(cli.hosts, "is_node", lambda: True)
    monkeypatch.setattr(cli.hosts, "home_name", lambda: "kmaster")
    assert cli.main(["connect", "off"]) == 1
    assert "runs at the home (kmaster)" in capsys.readouterr().err
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)
    assert cli.main(["connect", "cloudflare"]) == 1
    assert "TD-656" in capsys.readouterr().err
    assert ran == []


def test_a_lack_is_one_line_and_json_carries_it(monkeypatch, capsys):
    from shiftlead import cli

    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr(cli.hosts, "is_node", lambda: False)

    def lacking(*a, **k):
        raise connect.Lacking("the UI is not running (`ao service install`)")

    monkeypatch.setattr(connect, "connect_tailscale", lacking)
    assert cli.main(["connect", "tailscale"]) == 1
    assert capsys.readouterr().out == "lacking: route — the UI is not running (`ao service install`)\n"
    assert cli.main(["--json", "connect", "tailscale"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "lacking: route — the UI is not running (`ao service install`)"
    }
    monkeypatch.setattr(cli, "_reach", lambda: None)
    monkeypatch.setattr(
        connect, "route_line", lambda *a, **k: [{"check": "route", "verdict": "warning", "text": "route — none set"}]
    )
    assert cli.main(["connect"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "no route: the UI is reached over `ssh -L` — `ao connect tailscale`",
        "warning: route — none set",
    ]


def test_the_route_line_asks_the_port_it_is_given_and_none_at_route_port_0():
    """TD-2925: on an install with `--route-port 9123` the line asks 9123, never the default; with
    `--route-port 0` there is no listener to ask, and the line says so."""
    asked = []
    tailscale = {"route": "tailscale", "url": f"https://{DNS}", "allow": ["paul@example.com"]}

    def ask(port: int) -> dict:
        asked.append(port)
        listener = "plain" if port == 8765 else "route"
        return {"port": port, "state": "ui", "status": 200, "listener": listener, "refused": None}

    (row,) = connect.route_line(tailscale, 8765, 9123, ask=ask, run=Tailscale(serve=_serve("http://127.0.0.1:9123")))
    assert asked == [8765, 9123] and row["verdict"] == "ok"
    asked.clear()
    (row,) = connect.route_line(tailscale, 8765, 0, ask=ask, run=Tailscale())
    assert asked == [8765] and row["verdict"] == "lacking" and "no route listener" in row["text"]
