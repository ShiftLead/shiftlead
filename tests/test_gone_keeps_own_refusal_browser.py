"""TD-3199, design §4.5a *Queue card: gone — refresh*, §4.5 screen 12 *Refused* and §4.4 *A press is an operation*: a
row the reading no longer holds hides its controls and the failed operation's line of another page's press, the
home's, which is drawn on no page while the rows hold no row for its item. A refusal of this tab's own press (*Not
decided … Nothing was sent.*) stays drawn on the gone row, whether it was answered at once or ran as an operation first
(answered *running*, its failure the operation's end with `err.op` set, `AO.opMine` true), so the person still reads
that their press failed and that nothing was sent. Every operation's line, the home's and this tab's own, ends at its
target's next operation on every page: the `op` event of a press made elsewhere ends it here, and leaves the refusal
with no operation, which lasts until the item's next press or a reload.

Run in a browser, since what is seen is the page's stylesheet and script together: two items on a Queue card, drawn
by the real `app.js` and `app.css` on a page of its own origin (so `sessionStorage` holds this tab's operations) — one
refused by this page's press at once (`AO.drawPressErr`, no `op`), one this page pressed whose operation then failed
(`AO.drawPressErr` with its `op`, `AO.pressErrs` holding it as the press's path does), one carrying the home's line of
another page's press (`.rowerr[data-op]`, drawn by `AO.drawHeldErr`), and one carrying the home's line of this tab's
own operation (as after a reload) — all marked gone (`AO.qGone`), then the `op` event of another operation on each
target (`AO.opHeard`). Two ledger rows besides, this tab's own failed operation's line on one and the home's held line
on the other: a ledger row's `data-msg` (`ledger:<repo>:TD-n`) is not its operation's target (`ledger:<repo>#TD-n`,
`ops.ledger_target`), so the row names it in `data-target`, which the Queue's own render is held to in
`test_queue_answer_bar.py`."""

from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

from shiftlead.ui import ops

pytestmark = pytest.mark.integration

UI = pathlib.Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"
WORDS = "Not decided: the line moved on origin"

DRIVE = r"""
import json, sys, pathlib
from playwright.sync_api import sync_playwright
ui, words, lt = pathlib.Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
css, js = (ui / "static/app.css").read_text(), (ui / "static/app.js").read_text()
ROW = '''<div class="mailrow" data-msg="{m}"{t}><div class="qpress">asked</div>
<div class="row qabar"><button class="btn sm answer" data-answer="Go">Go</button></div>{extra}</div>'''
HELD = (f'<div class="st rowerr" role="alert" data-op="op-1" data-words="{words}" data-sent=""'
        ' data-actor="person">x</div>')
MINE = HELD.replace('data-op="op-1"', 'data-op="op-mine-load"')
EMPTY = '<div class="st rowerr" role="alert" hidden></div>'
# each row: its `data-msg`, its `data-target` (a ledger row's), and the target its operations carry
MSG = {k: f"repo:board:{k}" for k in ("own", "ownop", "held", "mineload")}
MSG.update({k: v["msg"] for k, v in lt.items()})
ATTR = {k: f' data-target="{v["attr"]}"' for k, v in lt.items()}
TARGET = {k: f"board:{k}" for k in ("own", "ownop", "held", "mineload")}
TARGET.update({k: v["target"] for k, v in lt.items()})
KEYS = tuple(MSG)
EXTRA = {"own": EMPTY, "ownop": EMPTY, "held": HELD, "mineload": MINE}
EXTRA.update({k: HELD if v["kind"] == "held" else EMPTY for k, v in lt.items()})
OWNOP = ["ownop", *(k for k, v in lt.items() if v["kind"] == "ownop")]
HELDS = ["held", "mineload", *(k for k, v in lt.items() if v["kind"] == "held")]
HTML = ("<!doctype html><html><head><style>" + css + "</style></head><body class='queuepage'>"
        "<div class='qcard' data-card='A'><div class='qrows'>"
        + "".join(ROW.format(m=MSG[k], t=ATTR.get(k, ""), extra=EXTRA[k]) for k in KEYS) + "</div></div></body></html>")
SEEN = '''([k, m]) => { const r = document.querySelector(`.mailrow[data-msg="${m}"]`);
  return [...r.querySelectorAll(".qpress.qp-err, .rowerr")].filter((e) => e.checkVisibility({visibilityProperty: true}))
    .map((e) => e.innerText.trim()).join(" "); }'''
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.route("http://gone.test/", lambda r: r.fulfill(body=HTML, content_type="text/html"))
    pg.goto("http://gone.test/")
    # this tab pressed `op-own` (answered *running*, then failed) and, before a reload, `op-mine-load`
    pg.evaluate("() => sessionStorage.setItem('ao.opsMine', 'op-own,op-mine-load')")
    pg.add_script_tag(content=js)
    pg.evaluate('''([w, msg, ownop, helds]) => {
      const row = (k) => document.querySelector(`.mailrow[data-msg="${msg[k]}"]`);
      AO.drawPressErr(row("own"), AO.pressErr(w, false, ""));
      ownop.forEach((k) => {
        AO.pressErrs[msg[k]] = AO.pressErr(w, false, "", "op-own");
        AO.drawPressErr(row(k), AO.pressErrs[msg[k]]);
      });
      helds.forEach((k) => {
        const r = row(k);
        if (!r.querySelector(".qpress.qp-err")) AO.drawHeldErr(r, r.querySelector(".rowerr[data-op]"));
      });
    }''', [words, MSG, OWNOP, HELDS])
    out["before"] = {k: pg.evaluate(SEEN, [k, MSG[k]]) for k in KEYS}
    pg.evaluate('''() => document.querySelectorAll(".mailrow").forEach((r) => AO.qGone(r, true, "gone — refresh"))''')
    out["gone"] = {k: pg.evaluate(SEEN, [k, MSG[k]]) for k in KEYS}
    pg.evaluate('''(ts) => ts.forEach((t, i) =>
      AO.opHeard({id: `op-next-${i}`, state: "running", target: t}))''', [TARGET[k] for k in KEYS])
    out["next"] = {k: pg.evaluate(SEEN, [k, MSG[k]]) for k in KEYS}
    out["next_lines"] = pg.evaluate('''(ms) => ms.map((m) =>
      document.querySelectorAll(`.mailrow[data-msg="${m}"] .qpress.qp-err`).length)''', [MSG[k] for k in KEYS])
    out["errors"] = errs
    b.close()
print(json.dumps(out))
"""


def test_a_gone_row_keeps_the_pages_own_refusal_and_the_rows_next_operation_ends_the_homes_line(browser_python):
    # two ledger rows as the Queue draws them: `data-msg` the row's id, `data-target` its operations' target
    lt = {}
    for k, kind, tid in (("lownop", "ownop", "TD-190"), ("lheld", "held", "TD-191")):
        target = ops.ledger_target({"row": "ledger", "name": "shiftlead", "id": tid})[1]
        lt[k] = {"msg": f"ledger:shiftlead:{tid}", "target": target, "attr": target, "kind": kind}
    assert lt["lownop"]["target"] == "ledger:shiftlead#TD-190"
    # mail rows (TD-3242's held line, `ops.lay_mail`): `data-msg` the bare entry id, the operation's target
    # `mail:<id>`, as the person inbox's row template names it in `data-target` (held in `test_queue_answer_bar.py`);
    # a blocked outcome's row adds its entry's, the target of the Lift the hold it draws (`ledger_lift_reply`)
    for k, kind, mid in (("mheld", "held", "m-abc123"), ("mownop", "ownop", "m-own456")):
        lt[k] = {"msg": mid, "target": f"mail:{mid}", "attr": f"mail:{mid}", "kind": kind}
    lift = "ledger:shiftlead#TD-192"
    lt["mlift"] = {"msg": "m-lift789", "target": lift, "attr": f"mail:m-lift789 {lift}", "kind": "ownop"}
    p = subprocess.run(
        [browser_python, "-c", DRIVE, str(UI), WORDS, json.dumps(lt)], capture_output=True, text=True, timeout=120
    )
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["errors"] == []
    own = f"{WORDS}. Nothing was sent."
    assert all(got["before"][k].startswith(own) for k in got["before"]), got["before"]
    # gone: this tab's own refusal is still read, with its *Nothing was sent.*, answered at once or by its operation's
    # end (the running-then-failed press), and after a reload; the home's line of another page's press goes with the row
    assert got["gone"]["own"] == own and got["gone"]["ownop"] == own, got["gone"]
    assert got["gone"]["mineload"].startswith(own) and got["gone"]["held"] == "", got["gone"]
    assert got["gone"]["lownop"] == own and got["gone"]["lheld"] == "", got["gone"]
    assert got["gone"]["mownop"] == own and got["gone"]["mlift"] == own and got["gone"]["mheld"] == "", got["gone"]
    # the row's next operation, pressed elsewhere: every operation's line ends, the refusal with no operation stays
    # a ledger row's too, whose target is not its `data-msg` (`ledger:<repo>#TD-n` against `ledger:<repo>:TD-n`)
    # a mail row's too, whose `data-msg` is the bare entry id, and a blocked outcome's, its Lift's target its entry's
    want = {"own": own, "ownop": "", "held": "", "mineload": "", "lownop": "", "lheld": ""}
    want.update({"mheld": "", "mownop": "", "mlift": ""})
    assert got["next"] == want, got["next"]
    assert got["next_lines"] == [1] + [0] * (len(want) - 1), got
