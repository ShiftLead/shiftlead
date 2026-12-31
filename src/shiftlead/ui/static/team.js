// A switched team's page (design §4.9d *The page*, §4.5a *Team page*, TD-2060). Every press is one `team_set`, the
// person's own act, with the version the page was drawn at; the host agent refuses a stale one. A save is drawn in place
// (`AO.drawAgain`, design §4.5 *Responsiveness*, rule 3, TD-3196), which runs this again on the region it draws.
AO.onDraw(function teamPage() {
  // each press timed by the page as `control` (§4.5 *Responsiveness*, TD-3191): its answer is drawn right after `post`
  // returns, so the frame after it is the answer's
  // untimed where app.js's clock is not loaded (a test that runs this file alone)
  const timed = (control, run) => (typeof window !== "undefined" && window.AO && window.AO.timePress
    ? window.AO.timePress(control, run) : run({ fetch: (u, i) => fetch(u, i) }));
  const post = (url, body, control) => timed(control, async (clock) => {
    const r = await clock.fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (r.ok) return { ok: true, got: await r.json() };
    let why = r.statusText;
    try { why = (await r.json()).detail || why; } catch (e) { /* the status line stands */ }
    return { ok: false, why };
  });
  // said on the page as it stands: an answer that lands after another save drew the page again in place is said in the
  // region drawn, never in the detached one this run bound to (`AO.liveOf`; app.js may be absent in a test of this file)
  const shout = (el, words) => {
    const at = (typeof AO !== "undefined" && AO.liveOf && AO.liveOf(el)) || el;
    at.textContent = words; at.hidden = false;
  };
  const AWAY = "The host agent did not answer, so nothing was changed.";

  // **+ New team** (§4.9d *New team*, TD-2063)
  const form = document.getElementById("teamnew");
  if (form) {
    const hosts = JSON.parse(form.dataset.hosts), teams = JSON.parse(form.dataset.teams);
    const declared = JSON.parse(form.dataset.declared);
    // a repo the home reads as unserved: the team is made, and cannot be started until it is cured (TD-2936)
    const unserved = JSON.parse(form.dataset.unserved || "{}");
    const lack = document.getElementById("teamnewunserved");
    const said = document.getElementById("teamnewsaid");
    const second = document.getElementById("teamnewsecond");
    // a name another home of the repo holds (§4.4c): said as it is typed, and the team still made
    const taken = JSON.parse(form.dataset.taken || "{}"), takenSaid = document.getElementById("teamnewtaken");
    const drawTaken = () => {
      const held = taken[form.elements.repo.value] || {};
      const why = held[form.elements.name.value.trim().toLowerCase()] || "";
      if (!takenSaid) return;
      takenSaid.textContent = why;
      takenSaid.hidden = !why;
    };
    // the names the ledger declares first, a deleted one among them, as the page's own `declared_line` writes them
    const drawLine = () => {
      const repo = form.elements.repo.value, seen = new Set();
      const names = [...(declared[repo] || []), ...(teams[repo] || []), form.elements.name.value.trim() || "<name>"];
      const line = names.filter((n) => !seen.has(n.toLowerCase()) && seen.add(n.toLowerCase()));
      document.getElementById("teamnewline").textContent = `Team = ${line.join(" | ")}`;
      drawTaken();
    };
    const redraw = () => {
      const repo = form.elements.repo.value;
      form.elements.host.replaceChildren(...(hosts[repo] || []).map((h) => new Option(h, h)));
      second.hidden = !(teams[repo] || []).length;
      const why = (unserved[repo] || []).join("; ");
      lack.textContent = why ? `${repo} is ${why} — the team cannot be started until it is cured` : "";
      lack.hidden = !why;
      drawLine();
    };
    document.getElementById("teamnewopen").addEventListener("click", () => {
      form.hidden = false;
      redraw();
      form.elements.name.focus();
    });
    document.getElementById("teamnewcancel").addEventListener("click", () => { form.hidden = true; });
    // on `input` too: a page drawn again in place (`AO.drawAgain`) puts back the repo and the name as typed with an
    // `input`, never a `change`; the repo comes before the host, so a host picked is put back among its own
    form.elements.repo.addEventListener("input", redraw);
    form.elements.repo.addEventListener("change", redraw);
    form.elements.name.addEventListener("input", drawLine);
    // drawn now, so a form left open across a save in place has its hosts, its warnings and its *Team =* line
    redraw();
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      said.hidden = true;
      const body = Object.fromEntries(["name", "label", "repo", "host", "flow"].map((k) => [k, form.elements[k].value.trim()]));
      if (!body.label) delete body.label;
      try {
        const r = await post("/api/teams/new", body, "team_new");
        if (r.ok) { location.href = `/teams/${encodeURIComponent(r.got.team)}`; return; }
        shout(said, r.why);
      } catch (e) { shout(said, AWAY); }
    });
  }

  // **Delete** (§4.9d *Delete*, TD-2063): a second press, as §4.5a's row says
  const del = document.getElementById("teamdelete");
  if (del) {
    const said = document.getElementById("teamdeletesaid");
    del.addEventListener("click", async () => {
      if (del.dataset.armed !== "1") {
        del.dataset.armed = "1";
        del.textContent = "Really delete?";
        return;
      }
      said.hidden = true;
      const team = del.dataset.team;
      AO.teamDelete(team, "");  // kept outside the button, which a save's draw in place replaces (TD-4309)
      try {
        // sent as an operation (§4.4 *A press is an operation*, TD-4309): it may wait on the code host
        await timed("team_delete", (clock) => AO.teamPost(`/api/teams/${encodeURIComponent(team)}/delete`,
          { version: del.dataset.version }, { clock, op: true, running: () => AO.teamDelete(team, "deleting…") }));
        location.href = "/teams";
        return;
      } catch (e) { shout(said, e instanceof TypeError ? AWAY : e.message); }
      AO.teamDelete(team, null);
    });
  }

  const box = document.getElementById("teamset");
  if (!box) return;
  const said = document.getElementById("teamsaid");
  const order = JSON.parse(box.dataset.order);
  // `wrote`: the fields this press sent, drawn as the read says; every other field keeps what is typed (design §4.5
  // *Responsiveness*, rule 3): a move, a remove, a label or a number writes none
  const send = (change, wrote = null) => timed("team_set", async (clock) => {
    said.hidden = true;
    try {
      const r = await clock.fetch(`/api/teams/${encodeURIComponent(box.dataset.team)}/set`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ...change, version: box.dataset.version }),
      });
      if (r.ok) {
        if (await AO.drawAgain(box, wrote)) return;
        shout(said, "Saved, but the page could not be read again to show it: reload to see it.");
        return;
      }
      let why = r.statusText;
      try { why = (await r.json()).detail || why; } catch (e) { /* the status line stands */ }
      shout(said, why);
    } catch (e) {
      shout(said, "The host agent did not answer, so nothing was changed.");
    }
  });
  // the flow pick and the switch preview (§4.9d *The flow pick and a switch*, §4.5a *Team page: the switch preview*,
  // TD-2062): a pick writes nothing; it reads what the switch would do, and **Switch now** is the switch itself
  const pick = document.getElementById("teamflow");
  const pane = document.getElementById("teamswitch");
  if (pick && pane) {
    const team = encodeURIComponent(box.dataset.team);
    const el = (tag, cls, text) => {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text !== undefined) e.textContent = text;
      return e;
    };
    let asked = pick.value;  // the flow whose preview is drawn, or the flow run: one pick is read once
    const keep = () => { pick.value = asked = pick.dataset.flow; pane.hidden = true; pane.replaceChildren(); };
    // oxlint-disable-next-line complexity -- TD-3741
    const draw = (flow, r) => {
      const from = pick.dataset.flow;
      const head = el("div", "note");
      head.append(el("b", "", `Switch ${box.dataset.team} from ${from} to ${flow}`));
      const parts = [head];
      const refused = r.ok ? r.got.refused : r.why;
      if (refused) parts.push(el("div", "note warn", refused));
      if (r.ok && !refused) {
        const records = r.got.records || [];
        if (!records.length) parts.push(el("div", "note", "No entry of this team is in a stage, so none is moved."));
        else {
          const list = el("ul", "teamswitchlist");
          for (const x of records) {
            const li = el("li", `teamswitchrow case-${x.case}`);
            li.append(el("b", "", x.id), " ", el("span", "note mono", x.stage), " ", el("span", "", x.line));
            list.append(li);
          }
          parts.push(list);
        }
        if (r.got.none_ended) parts.push(el("div", "note", "No session is ended."));
        if ((r.got.drops || []).length) {
          parts.push(el("div", "note", `The sessions-at-once numbers of ${r.got.drops.join(", ")} are dropped: ${flow} has no such stage.`));
        }
      }
      const go = el("button", "btn sm", "Switch now");
      go.type = "button";
      go.disabled = Boolean(refused);
      const no = el("button", "btn sm ghost", `Keep ${from}`);
      no.type = "button";
      no.addEventListener("click", keep);
      go.addEventListener("click", async () => {
        go.disabled = no.disabled = pick.disabled = true;  // one switch at a time: the pick waits for its answer
        said.hidden = true;
        try {
          const done = await post(`/api/teams/${team}/switch`, { flow, version: box.dataset.version }, "team_switch");
          if (done.ok) {
            if (await AO.drawAgain(box, pick)) return;  // it wrote the flow pick alone
            shout(said, "Switched, but the page could not be read again to show it: reload to see it.");
            return;
          }
          shout(said, done.why);
        } catch (e) { shout(said, AWAY); }
        go.disabled = no.disabled = pick.disabled = false;
      });
      const row = el("div", "row gap wrap");
      row.append(go, no);
      parts.push(row);
      pane.replaceChildren(...parts);
      pane.hidden = false;
    };
    // on `input` as well as `change`: a page drawn again in place (`AO.drawAgain`) puts a pick back as made with an
    // `input` alone, and its preview is read again for the region drawn
    const preview = async () => {
      const flow = pick.value;
      if (flow === asked) return;
      if (flow === pick.dataset.flow) return keep();
      asked = flow;
      pane.replaceChildren(el("div", "note", `Reading what a switch to ${flow} would do…`));
      pane.hidden = false;
      let r;
      try {
        const got = await fetch(`/api/teams/${team}/switch-preview?flow=${encodeURIComponent(flow)}`);
        if (got.ok) r = { ok: true, got: await got.json() };
        else {
          let why = got.statusText;
          try { why = (await got.json()).detail || why; } catch (e) { /* the status line stands */ }
          r = { ok: false, why: `No preview, so it cannot be switched now: ${why}` };
        }
      } catch (e) { r = { ok: false, why: "The host agent did not answer, so there is no preview." }; }
      if (pick.value === flow) draw(flow, r);  // a later pick's read wins
    };
    pick.addEventListener("input", preview);
    pick.addEventListener("change", preview);
  }

  const label = document.getElementById("teamlabel");
  if (label) label.addEventListener("click", () => {
    const now = prompt("The team's label (empty clears it)", label.dataset.label);
    if (now !== null && now !== label.dataset.label) send({ label: now });
  });
  const add = document.getElementById("teamadd");
  if (add) add.addEventListener("click", () => {
    // a node team's typed login where one is typed, else the pick (§4.5 screen 16)
    const typed = document.getElementById("teamaddtyped"), picker = document.getElementById("teamaddpick");
    const key = (typed ? typed.value.trim() : "") || (picker ? picker.value : "");
    if (key) send({ logins: [...order, key] }, [typed, picker].filter(Boolean));
  });
  AO.cures(box, { say: (words) => shout(said, words), add: (key) => send({ logins: [...order, key] }) });
  // oxlint-disable-next-line complexity -- TD-3741
  box.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b || b.disabled) return;
    const row = b.closest("[data-login]");
    const num = b.closest("[data-key]");
    if (row && b.dataset.move) {
      const list = [...order], at = list.indexOf(row.dataset.login), to = at + Number(b.dataset.move);
      [list[at], list[to]] = [list[to], list[at]];
      send({ logins: list });
    } else if (row && "drop" in b.dataset) {
      send({ logins: order.filter((k) => k !== row.dataset.login) });
    } else if (num && b.dataset.number) {
      const n = Number(num.querySelector(".mono").textContent) + Number(b.dataset.number);
      send({ at_once: { [num.dataset.key]: n } });
    } else if (num && "removeNumber" in b.dataset) {
      send({ at_once: { [num.dataset.key]: null } });
    } else if (b.dataset.mostSet) {
      send({ most: Number(b.dataset.mostSet) });
    } else if (b.dataset.mostStep) {
      send({ most: Number(b.closest("[data-most]").dataset.most) + Number(b.dataset.mostStep) });
    } else if ("mostClear" in b.dataset) {
      send({ clear: "most" });
    }
  });
});
