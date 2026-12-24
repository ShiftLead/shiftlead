/* shiftlead client: /events patches cards by id; Focus drives xterm.js over /term/<id>.
   No framework, no build step (design §4.5). Browser mechanics per design §4.5 "Browser mechanics". */
(function () {
  const AO = (window.AO = {});
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const store = {
    get(k, d) { try { const v = localStorage.getItem("ao." + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem("ao." + k, JSON.stringify(v)); } catch (e) {} },
  };

  // The page's one reader of an entry's id (design §4.4 *One place knows the form*, TD-3603), held equal to
  // `sessionorc.entryid` by shared cases, and the only place in this file that knows the form.
  AO.entryIds = (prefixes = ["TD"]) => {
    const alt = `(?:${prefixes.join("|")})`, id = `${alt}-\\d+`;
    const path = "[\\w.-]+(?:/[\\w.-]+)*";  // a checkout's name or its origin's path
    return {
      // the entries a text names, in order, each once, numbered as the ledger writes them: `entryid.read`
      refs(text) {
        const s = String(text || ""), seen = [];
        for (const m of s.matchAll(new RegExp(`(?<![\\w-])(?:(${path})#)?(${alt})-(\\d+)\\b`, "g"))) {
          let repo = m[1] || "";
          if (repo && m.index && s[m.index - 1] === "/") repo = repo.slice(repo.lastIndexOf("/") + 1);
          if (repo.includes("/")) repo = repo.toLowerCase();
          const ref = `${repo ? repo + "#" : ""}${m[2]}-${String(parseInt(m[3], 10)).padStart(3, "0")}`;
          if (!seen.includes(ref)) seen.push(ref);
        }
        return seen;
      },
      upper: (text) => String(text).replace(new RegExp(`\\b${alt}-(?=\\d)`, "gi"), (m) => m.toUpperCase()),
      isRef: (w) => new RegExp(`^(?:${path}#)?${id}$`).test(w),
      // a lower-cased id as a find's text writes it, bare or behind a checkout's name
      isFindRef: (w) => new RegExp(`^(?:[\\w.-]+#)?${id.toLowerCase()}$`).test(w),
      endsInId: (text) => new RegExp(`${id}$`).test(text),
      any: /^[A-Za-z]+-\d+$/,  // any prefix, as a ledger row's own id is read
    };
  };

  // The states of a session that has ended, as `sessionorc.models.DEAD` has them, written here alone (TD-3425): a test
  // holds the two equal. `v` is a record as drawn; one that is missing has not ended.
  AO.DEAD = ["exited", "closed"];
  AO.ended = (v) => !!v && AO.DEAD.includes(v.state);

  // ---- theme (token swap; system default, manual toggle remembered) ----
  function applyTheme() {
    // the same read as `base.html`'s `<head>` makes before the first paint (TD-737): a stored value that
    // is not a theme is the system's, and a system that cannot be read is dark — else the two disagree
    let t = store.get("theme", null);
    if (t !== "dark" && t !== "light") {
      try { t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; } catch (e) { t = "dark"; }
    }
    document.documentElement.dataset.theme = t;
  }
  applyTheme();

  // ---- the terminal's look (design goal 12, §4.6, TD-038) ----
  // One place, because it was three: the pane's font and size are here, not repeated at the call
  // site. The palette is VS Code's Dark Modern terminal, so the same Claude Code output is the same
  // colour in Focus as in the editor's terminal beside it — which is the point of goal 2, driving
  // the session in place. Goal 12 keeps the pane dark whatever the page theme is, so these are
  // literals rather than tokens: `--term` follows the theme and this must not.
  AO.TERM_OPTS = { cursorBlink: true, fontFamily: '"JetBrains Mono", "Cascadia Code", Menlo, Consolas, monospace', fontSize: 13, lineHeight: 1.2, letterSpacing: 0 };
  AO.TERM_THEME = {
    background: "#0b0e12",  // the app's own dark, not VS Code's #1f1f1f: the pane sits in this chrome
    foreground: "#cccccc", cursor: "#aeafad", cursorAccent: "#0b0e12", selectionBackground: "#264f78",
    black: "#000000", red: "#cd3131", green: "#0dbc79", yellow: "#e5e510",
    blue: "#2472c8", magenta: "#bc3fbc", cyan: "#11a8cd", white: "#e5e5e5",
    brightBlack: "#666666", brightRed: "#f14c4c", brightGreen: "#23d18b", brightYellow: "#f5f543",
    brightBlue: "#3b8eea", brightMagenta: "#d670d6", brightCyan: "#29b8db", brightWhite: "#e5e5e5",
  };

  // The WebGL renderer (TD-038 (c)): crisper and lighter than the DOM renderer's element per cell,
  // and what VS Code's terminal uses. Without WebGL, or when the GPU takes the context back, the
  // DOM renderer simply stays or returns, so this can only ever improve the pane.
  AO.termRenderer = function (term) {
    if (typeof WebglAddon === "undefined") return;
    try {
      const gl = new WebglAddon.WebglAddon();
      gl.onContextLoss(() => gl.dispose());
      term.loadAddon(gl);
    } catch (e) { /* no WebGL here: the DOM renderer draws the pane */ }
  };
  // Character widths by Unicode 15 with grapheme clusters (goal 12, TD-1912, TD-1918): xterm.js's own tables
  // are Unicode 6, so an emoji, a wide symbol, a ZWJ sequence or an emoji presentation selector would take
  // other cells than tmux gives it and every line after it would drift. The `unicode` API is a proposed one,
  // so the terminal is built with `allowProposedApi`.
  AO.termUnicode = function (term) {
    if (typeof UnicodeGraphemesAddon === "undefined") return;
    term.loadAddon(new UnicodeGraphemesAddon.UnicodeGraphemesAddon());
    term.unicode.activeVersion = "15-graphemes";
  };
  // xterm.js measures a cell once, at open; the bundled face (app.css) may still be on its way, and
  // a cell measured on the fallback font leaves every glyph misplaced once it lands. So when the
  // face was not ready at open, measure again when it is. Two sets, because xterm.js ignores an
  // option set to the value it already has.
  // The grid is the pane's (§4.6, TD-1919): a face changes how many of its columns the box shows, never the grid, so
  // what follows the new cell is the terminal's own `relayout` (its pixel size and the view), where it has one.
  AO.termFont = function (term) {
    const spec = `${AO.TERM_OPTS.fontSize}px ${AO.termFace || '"JetBrains Mono"'}`;
    if (!document.fonts || document.fonts.check(spec)) return;
    document.fonts.load(spec).then(() => {
      term.options.fontFamily = "monospace";
      term.options.fontFamily = AO.TERM_OPTS.fontFamily;
      AO.terms.forEach((t) => { if (t.term === term && t.relayout) t.relayout(); });
    }).catch(() => { /* the fallback stack stays: still a monospace pane */ });
  };
  // The person's face and size (goal 12, §5 `person.terminal`, the Settings page; TD-148): the page
  // is drawn with them on `<body>`, and a Save on the Settings page tells this browser's other tabs
  // at once, so every open terminal takes them without a reload. `monospace` always ends the stack;
  // ligatures stay off (xterm.js draws none without its addon, which is never loaded).
  AO.terms = [];
  AO.termFamily = (face) => (face ? `"${String(face).replace(/["\\]/g, "")}", monospace` : '"JetBrains Mono", "Cascadia Code", Menlo, Consolas, monospace');
  // **A pinch** (§4.5a *a pinch*, TD-1301): on a phone two fingers set the terminal's font size, 9–16 px, kept in this
  // browser in place of `person.terminal.size` on its narrow screen alone — read only while the narrow query holds,
  // so the same browser's desktop page keeps the setting. Pure but for the storage, for a test.
  AO.PINCH_MIN = 9; AO.PINCH_MAX = 16;
  // a size, clamped; null for anything that is not a finite number, which no caller sets
  AO.pinchClamp = (n) => {
    const v = Number(n);
    return Number.isFinite(v) ? Math.min(AO.PINCH_MAX, Math.max(AO.PINCH_MIN, Math.round(v))) : null;
  };
  AO.pinchKept = function () {
    // read off the page itself: this runs at load, before the phone's helpers below are defined
    const c = document.documentElement && document.documentElement.classList;
    if (!(c && c.contains("phonefocus"))) return null;
    const v = store.get("term.pinch", null);
    return typeof v === "number" && isFinite(v) ? AO.pinchClamp(v) : null;
  };
  AO.pinchKeep = (n) => { const v = AO.pinchClamp(n); if (v != null) store.set("term.pinch", v); };
  // the size a terminal is drawn at: the kept pinch first, then the setting (a Save's broadcast included), else 13
  AO.termSize = function (look) {
    const kept = AO.pinchKept();
    if (kept != null) return kept;
    const size = Number(look && look.size);
    return size >= 8 && size <= 32 ? size : 13;
  };
  AO.setTermLook = function (look) {
    AO.termLook = look || {};  // the setting as last heard: a crossing of the narrow query draws it again
    const face = look && look.face ? String(look.face) : "";
    AO.TERM_OPTS.fontSize = AO.termSize(look);
    AO.TERM_OPTS.fontFamily = AO.termFamily(face);
    AO.termFace = face ? `"${face.replace(/["\\]/g, "")}"` : "";
    AO.terms.forEach(({ term, relayout }) => {
      term.options.fontSize = AO.TERM_OPTS.fontSize;
      term.options.fontFamily = AO.TERM_OPTS.fontFamily;
      if (relayout) relayout();  // the grid stays the pane's: only its pixels and the view follow the cell
      AO.termFont(term);
    });
  };
  if (document.body && document.body.dataset) AO.setTermLook({ size: document.body.dataset.termSize, face: document.body.dataset.termFace });
  AO.termChan = (() => { try { return new BroadcastChannel("ao-term"); } catch (e) { return null; } })();
  if (AO.termChan) AO.termChan.onmessage = (e) => AO.setTermLook(e.data || {});
  if (AO.termChan && AO.termChan.unref) AO.termChan.unref();  // node's probes (tests) only: a browser has no unref

  // ---- toasts: the one error surface (design §4.5) ----
  // `wait` makes **a toast that waits** (§4.5 screen 6 *A control answers the press*, TD-340): no
  // clock until `settle(text, ok, href)` rewrites it with the answer and starts one. `sticky` makes one
  // that stays until it is pressed (a blocked open's, TD-810: the page is the only place it shows).
  // `ms`, when given, replaces the clock's length (a copy's note stays 7 s and keeps its colour, TD-1267).
  // Returns the toast.
  AO.toast = function (text, ok, href, wait, sticky, ms) {
    const el = document.createElement("div");
    const draw = (t, good, link) => {
      el.className = "toast" + (good ? " ok" : "");
      el.textContent = t;
      // a toast that names a thing links to its page (*handed to techlead-ao-1 · m-…*, TD-219 slice 4)
      if (link) { const a = document.createElement("a"); a.href = link; a.textContent = " open"; el.appendChild(a); }
      if (sticky) { el.style.cursor = "pointer"; el.onclick = () => el.remove(); }
      else setTimeout(() => el.remove(), ms || (link ? 10000 : good ? 3000 : 7000));  // a link needs the time to be pressed
    };
    el.settle = (t, good, link) => { draw(t, good, link); return el; };
    const box = $("#toasts");
    if (wait) { el.className = "toast wait"; el.textContent = text; } else draw(text, ok, href);
    if (box) box.appendChild(el);
    return el;
  };

  // **A selection is one screen, and a copy is its rows** (§4.6, TD-1263, TD-1267): the pane says so at the two
  // moments the limit bites, as a note on the toast the copy or the release already draws. A drag's pointer is
  // past an edge once it is a screen row's height or more above the screen's top or below its bottom.
  AO.pastEdge = function (clientY, rect, cell) {
    if (clientY <= rect.top - cell) return "top";
    if (clientY >= rect.bottom + cell) return "bottom";
    return null;
  };
  // …the drag's mark, `{drag, edge}`, over the page's mouse events: a press on the terminal resets it and starts a
  // drag unless it is a Shift press (or not the primary button); a crossing while the drag is held sets the edge,
  // the last crossed winning, and a return keeps it; a release fires the edge once, only if the drag moved the
  // selection, and clears it
  AO.edgeMark = function (mark, ev) {
    const m = mark || { drag: false, edge: null };
    if (ev.type === "down") return { mark: { drag: !ev.shift, edge: null }, fire: null };
    if (ev.type === "move") return { mark: m.drag && ev.edge ? { drag: true, edge: ev.edge } : m, fire: null };
    if (ev.type === "up") return { mark: { drag: false, edge: null }, fire: m.drag && ev.moved ? m.edge : null };
    return { mark: m, fire: null };
  };
  // …a press on the terminal as the mark reads it: a Shift press, or any button but the primary, starts no drag
  AO.pressEvent = function (e) {
    return { type: "down", shift: !!e.shiftKey || e.button !== 0 };
  };
  // …what a release that moved the selection does (TD-1279): the fired edge stands only where the selection
  // touches that row (`pos` xterm's selection position, `rows` the screen's); with copy on select on (and not
  // disabled) a selection is copied, carrying the edge; else the edge alone draws its note. `act` is `copy`,
  // `note` or null
  AO.releaseAct = function ({ fire, pos, rows, copyOn, text }) {
    const edge = pos && (fire === "top" ? pos.start.y === 0 : fire === "bottom" && pos.end.y === rows - 1) ? fire : null;
    if (copyOn) return { act: text ? "copy" : null, edge };
    return { act: edge ? "note" : null, edge };
  };
  // …the note's words, or "": the edge's first; else the first copy of several rows on the page's load, only
  // where the header draws **Transcript**
  AO.copyNote = function ({ edge, multi, flagFree, transcript }) {
    if (edge) return transcript ? "the selection stops at the screen's edge; Transcript has the whole conversation"
      : "the selection stops at the screen's edge: copy a screen at a time";
    return multi && flagFree && transcript ? "as the screen's rows; Transcript has wrapped lines whole" : "";
  };
  // …a copy of `text` through `write` (the clipboard's), its toast after a dash with the note. The first-copy
  // flag (`state.firstFree`) is taken as the write is called, so two quick copies draw one note, and given back
  // if the write is refused, whose toast carries the edge's note alone. Returns the write's promise.
  AO.copyWith = function ({ text, edge, transcript, state, write, toast }) {
    const note = AO.copyNote({ edge, multi: text.includes("\n"), flagFree: state.firstFree, transcript });
    const first = !!note && !edge;
    if (first) state.firstFree = false;
    const say = (t, ok, n) => (n ? toast(`${t} — ${n}`, ok, undefined, undefined, undefined, 7000) : toast(t, ok));
    // a write that throws (no clipboard outside a secure context) is a refusal too
    return Promise.resolve().then(() => write(text)).then(() => say("copied", true, note), () => {
      if (first) state.firstFree = true;
      say("clipboard blocked (needs https or localhost)", false, edge ? note : "");
    });
  };

  // The Focus pane's **copy on select** (§4.5a, TD-174): written to the person's settings, which
  // every browser reads; a refusal puts the box back and says why.
  AO.setCopyOnSelect = (box) => AO.timePress("copy_on_select", async (clock) => {
    const want = !!box.checked;
    try {
      const r = await clock.fetch("/api/settings/person", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ terminal: { copy_on_select: want } }),
      });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      AO.toast(want ? "copy on select: on" : "copy on select: off", true);
    } catch (e) {
      box.checked = !want;
      AO.toast(`copy on select not saved: ${e.message}`);
      clock.refused = true;
    }
  });

  // ---- actions: every data-act button posts to /api/sessions/<id>/<act> ----
  // `press` (a board's or a ledger's press, §4.4 *A press is an operation*, TD-3193): `{was, msg}`, the pressed row's
  // signature as the row carries it and its entry id. The press is sent as an operation — an `id` made here, the
  // page's wait (150 ms) and `was` — and a press answered *running* is answered here when its operation ends, so what
  // the press draws is what its call's return drew before (rule 0)
  async function act(id, action, body, press) {
    // an orphaned question's answer — a Reply, a suggested answer, Go with it — is one too (TD-3242)
    // …and a session's Close and Resume (TD-3195)
    const asOp = !!press && (id === "person" ? action === "board" || action === "ledger"
      || (!!press.orphan && (action === "reply" || action === "gowithit")) : action === "close" || action === "resume");
    const op = asOp ? AO.mintKey() : "";
    if (asOp) { body = { ...(body || {}), op, wait: AO.OP_WAIT, was: press.was || "" }; AO.opMineAdd(op); }
    // the top bar's person inbox is no session: its Reply and delete have their own routes (§4.5a)
    const r = await fetch(id === "person" ? `/api/person/${action}` : `/api/sessions/${id}/${action}`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}),
    });
    AO.pressKeep(r.headers && r.headers.get ? r.headers.get("X-Rows-Press") : null);  // done, refused or failed: the serial this page's re-read sends
    if (!r.ok) {
      let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {}
      const err = new Error(t); err.status = r.status;  // a 503 is a verdict unknown (TD-806)
      // a press whose operation opened and failed within the wait: the refusal names it, so its line ends at the
      // target's next operation, as an operation's end does (§4.4, TD-3199); a refusal from memory names none
      const named = asOp ? r.headers.get("x-ao-op") || "" : "";
      if (named) { err.op = named; AO.opMineAdd(named); }
      throw err;
    }
    const res = await r.json();
    // a Resume's answer names the form a later failure lands on: left to `AO.startedOr`, which waits on it
    return asOp && !(res && res.form_on_fail) ? AO.opAnswer(res, press) : res;
  }
  AO.act = act;
  // a press's answer: one answered *running* is waited on to its operation's end, whose result is the call's return
  AO.opAnswer = (res, press) => {
    if (!res || res.state !== "running" || !res.op) return res;
    AO.pressRunning(press.clock);  // the verb under way is the press's answer; its end is the third figure (TD-3242)
    return AO.opWait(res.op, res.started, press.msg || "");
  };
  // a Start session or a Resume whose create failed after its press was answered *running* lands on the form, as a
  // refusal answered at once does: the route's own URL with the home's words on it
  AO.formWith = (url, why) => `${url}${url.includes("?") ? "&" : "?"}why=${encodeURIComponent(why)}`;
  // a start whose operation the home no longer keeps (done ten minutes ago) has no session to name: no Focus page
  AO.START_LOST = "started — the page lost its answer: it is on Sessions";
  // a session's start, its press sent as an operation: `{id}` once it has started, `{form, why}` where it failed, or
  // `{lost, why}` where it ended and the page lost its answer
  AO.startedOr = async (res, press) => {
    if (!res.form_on_fail) return res;
    try {
      const made = await AO.opAnswer(res, press);
      if (!made || !made.id) return { ok: false, lost: true, why: AO.START_LOST };
      return { ...res, id: made.id, name: made.name || res.name };
    } catch (e) { return { ok: false, form: AO.formWith(res.form_on_fail, e.message), why: e.message }; }
  };
  // §4.5 *A press asks a build; only its own page's re-read waits* (TD-3262): the last press serial this tab was
  // answered with (`X-Rows-Press`) and when, kept `AO.PRESS_AGE` (the server's `COOKIE_AGE`) in the tab's session
  // storage, so the message page's reload after its own press carries it too. `AO.pressNow()` is it, or 0 past its age.
  AO.PRESS_AGE = 10000;
  AO.pressKeep = (raw) => {
    const n = parseInt(raw || "", 10);
    if (!(n > 0)) return;
    try { sessionStorage.setItem("ao.press", JSON.stringify({ n, at: Date.now() })); } catch (e) { /* no storage */ }
  };
  AO.pressNow = (now) => {
    let p = null;
    try { p = JSON.parse(sessionStorage.getItem("ao.press") || "null"); } catch (e) { p = null; }
    return p && p.n > 0 && (now === undefined ? Date.now() : now) - p.at < AO.PRESS_AGE ? p.n : 0;
  };
  // §4.5 *Responsiveness* rule 4 *Unasked reads are spaced* (TD-3482): is a move inside the page's own press? For
  // `AO.PRESS_AGE` after a press is answered (`AO.pressNow`), and after an operation of this tab's own ends — a time of
  // its own (`ao.opend`), since a press answered *running* has spent its age by then; it renews no press serial
  AO.opEndNow = () => { try { sessionStorage.setItem("ao.opend", String(Date.now())); } catch (e) { /* no storage */ } };
  AO.pressNear = (now = Date.now()) => {
    if (AO.pressNow(now)) return true;
    let at = 0;
    try { at = Number(sessionStorage.getItem("ao.opend")) || 0; } catch (e) { /* no storage */ }
    return at > 0 && now - at < AO.PRESS_AGE;
  };
  // …a re-read's query with it: `press=<n>` where a press of this page's is within its age
  AO.withPress = (q) => { const n = AO.pressNow(); if (n) q.set("press", String(n)); return q; };

  // §4.4 *A press is an operation* (TD-3193): the operations this page waits on, by id. Kept in the tab's session
  // storage with the home's start time and the row's entry id, so a load asks after them (`AO.opsResume`); ended by
  // the operation's `op` event on the stream, or by an ask (`GET /api/ops`) — at once on a load, and with each poll
  // where the page has no stream.
  AO.OP_WAIT = 0.15;
  AO.OP_RESTART = "the home restarted while this was under way — look before you press again";
  const opWaiters = {};
  const opStore = {
    read() { try { return JSON.parse(sessionStorage.getItem("ao.ops") || "{}") || {}; } catch (e) { return {}; } },
    write(v) { try { sessionStorage.setItem("ao.ops", JSON.stringify(v)); } catch (e) { /* no storage: no resume */ } },
    put(id, rec) { const v = this.read(); v[id] = rec; this.write(v); },
    drop(id) { const v = this.read(); delete v[id]; this.write(v); },
  };
  // the operations this tab made: their failed line draws no *by <name>* here (§4.4)
  AO.opMine = (id) => { try { return (sessionStorage.getItem("ao.opsMine") || "").split(",").includes(id); } catch (e) { return false; } };
  const opMineAdd = AO.opMineAdd = (id) => {
    try {
      const was = (sessionStorage.getItem("ao.opsMine") || "").split(",").filter(Boolean).slice(-49);
      sessionStorage.setItem("ao.opsMine", [...was, id].join(","));
    } catch (e) { /* no storage */ }
  };
  // a running press the person made on another page reads its verb with their name, *deciding — by you, on another
  // page* (§4.4 *A press is an operation*, TD-3242): the rows give the words (`data-opother`), and a page draws them
  // where the operation is not one it made; a session's press carries its name in the rows' own words
  AO.drawOpBy = function (root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("[data-opby]").forEach((el) => {
      if (!AO.opMine(el.dataset.opby) && el.dataset.opother) el.textContent = el.dataset.opother;
    });
  };
  // the counts an operation's end carries (§4.4 *It is never behind a press*, TD-3255), written as the page's
  // `rows_at` — the cookie a press's answer sets (`rows.COOKIE`, its ten seconds `rows.COOKIE_AGE`), packed as `_pack`
  // packs it — so the re-read on the end, and a load after it, wait for rows at or past what the write moved. Merged
  // into what the cookie already holds, the later of each count (`rows.later`), so one end never draws back the
  // counts an earlier press is still waiting on; an end that names nothing writes nothing
  AO.rowsAtHeld = function () {
    if (typeof document === "undefined") return null;
    const m = /(?:^|;\s*)rows_at=([^;]*)/.exec(document.cookie || "");
    if (!m || !m[1]) return null;
    try {
      const b64 = m[1].replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (m[1].length % 4)) % 4);
      const got = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))));
      return got && typeof got === "object" ? got : null;
    } catch (e) { return null; }
  };
  AO.rowsLater = function (a, b) {
    const n = Object.assign({}, (a && a.n) || {});
    Object.entries((b && b.n) || {}).forEach(([r, v]) => {
      if (v === null || v === undefined) return;
      n[r] = n[r] === null || n[r] === undefined ? v : Math.max(n[r], v);
    });
    const out = { n };
    ["rev", "rank"].forEach((k) => {
      const xs = [a && a[k], b && b[k]].filter((x) => x !== null && x !== undefined);
      out[k] = xs.length ? Math.max(...xs) : null;
    });
    return out;
  };
  AO.rowsAt = function (counts) {
    if (!counts || typeof counts !== "object" || typeof document === "undefined") return;
    const names = Object.values(counts.n || {}).some((v) => v !== null && v !== undefined)
      || ["rev", "rank"].some((k) => counts[k] !== null && counts[k] !== undefined);
    if (!names) return;
    try {
      const raw = new TextEncoder().encode(JSON.stringify(AO.rowsLater(AO.rowsAtHeld(), counts)));
      const b64 = btoa(String.fromCharCode(...raw)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
      document.cookie = `rows_at=${b64}; max-age=10; path=/; samesite=strict`;
    } catch (e) { /* no cookie: the re-read draws what it finds, and the `rows` push puts it right */ }
  };
  // the operation's end as its call's return would have been: done, its result; failed, a refusal in its words, sent
  // or not as the home says; unknown to the home, ended (its re-read says what landed), unless the home restarted
  const opEnded = AO.opEnded = (op) => {
    AO.rowsAt(op.counts);
    if (op.state === "done") return { ok: true, value: op.result || {} };
    const err = new Error(op.error || "it failed"); err.status = op.sent ? 503 : 409; err.op = op.id; err.sent = !!op.sent;
    return { ok: false, value: err };
  };
  AO.opWait = function (id, started, msg) {
    opStore.put(id, { started: started || "", msg: msg || "" });
    opMineAdd(id);
    return new Promise((resolve, reject) => {
      // the operation's end, done, failed or unknown to the home: the gate's press window counts from it
      opWaiters[id] = (end) => { delete opWaiters[id]; opStore.drop(id); AO.opEndNow(); (end.ok ? resolve : reject)(end.value); };
      opPollSoon();
    });
  };
  AO.opHeard = function (op) {
    AO.startHeard(op);
    if (op && op.id && op.state === "running") AO.opEndsLines(op);
    if (!op || !op.id || op.state === "running") return;
    const w = opWaiters[op.id];
    if (w) w(opEnded(op));
  };
  // §4.4 *A start under way is drawn on every page* (TD-3523): the running starts by operation id, each `{name, team,
  // repo, entry}` as the server tells it, drawn as one line in the team's group and on the entry's Queue cards. Told
  // by the stream's `op` events, asked when it comes up, and asked again while a line stands, so one the stream
  // dropped, or a restart of the home, leaves none behind
  const starts = AO.starts = {};
  const startsOver = new Set();  // ended: an ask answered before the end must not draw it again
  let startsTimer = null;
  const startsPoll = () => {
    if (startsTimer || !Object.keys(starts).length) return;
    startsTimer = setTimeout(() => { startsTimer = null; AO.startsAsk(); }, 5000);
  };
  AO.startHeard = function (op) {
    if (!op || !op.id) return;
    if (op.state !== "running") {
      startsOver.add(op.id);
      if (!starts[op.id]) return;
      delete starts[op.id];
    } else {
      if (!op.starting || startsOver.has(op.id)) return;
      starts[op.id] = op.starting;
    }
    AO.drawStarts();
    startsPoll();
  };
  AO.startsAsk = async function () {
    const before = Object.keys(starts);
    try {
      const r = await fetch("/api/ops?running=1");
      if (r.ok) {
        const got = await r.json(), now = {};
        (got.ops || []).forEach((o) => { if (o.starting && !startsOver.has(o.id)) now[o.id] = o.starting; });
        before.forEach((id) => { if (!now[id]) delete starts[id]; });
        Object.assign(starts, now);
        AO.drawStarts();
      }
    } catch (e) { /* asked again below */ }
    startsPoll();
  };
  AO.drawStarts = function () {
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    document.querySelectorAll(".startline").forEach((el) => el.remove());
    const box = document.querySelector("#groups"), page = document.querySelector("#repopage");
    Object.values(starts).forEach((s) => {
      const line = () => {
        const el = document.createElement("div");
        el.className = "startline note";  // no live role: it is drawn again at each delta and re-read
        el.textContent = `starting ${s.name}…`;
        return el;
      };
      if (box) {
        const sec = [...box.querySelectorAll(".tgroup")].find((x) => (s.team ? x.dataset.team === s.team
          : !x.dataset.team && x.dataset.key !== "director" && x.dataset.repo === s.repo));
        if (sec) sec.insertBefore(line(), sec.querySelector(".grid"));
        else if (!page || page.dataset.repo === s.repo) box.prepend(line());
      }
      if (!s.entry) return;
      document.querySelectorAll(".qcard[data-ids]").forEach((c) => {
        // under the title's line, above the questions the header draws, so a long card shows it at its top
        if (!c.dataset.ids.split(" ").includes(s.entry)) return;
        const title = c.querySelector(".qhead .qright"), rows = !title && c.querySelector(".brows");
        if (title) title.after(line());
        else if (rows) rows.prepend(line());  // a Repo page board's card has no header: above its rows
      });
    });
  };
  // an operation's failed line ends at its target's next operation, as the home ends it (§4.4, TD-3199): on every
  // page, a row the reading no longer holds among them, whose node is kept as drawn; this tab's own failed operation's
  // line too, which a gone row keeps till then. A refusal the page holds with no operation (answered at once) is left
  // until the item's next press here or a reload
  AO.opEndsLines = function (op) {
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    const ts = [op.target, ...(op.also || [])].filter(Boolean);
    if (AO.answersEnds) AO.answersEnds(op, ts);
    document.querySelectorAll(".mailrow[data-msg]").forEach((r) => {
      // a board row's `data-msg` ends with its target; a ledger row names its own in `data-target` (its `data-msg`,
      // `ledger:<repo>:TD-n`, is not the operation's `ledger:<repo>#TD-n`), and a mail row its `mail:<entry id>`, with
      // its entry's `ledger:<repo>#TD-n` where it draws a blocked outcome's Lift the hold — space-separated
      const m = r.dataset.msg, own = (r.dataset.target || "").split(" ").filter(Boolean);
      if (!ts.some((t) => own.includes(t) || m === t || m.endsWith(`:${t}`))) return;
      // the home's line: marked held, or this tab's own drawn from the rows after a load (`.rowerr[data-op]`)
      const mine = AO.pressErrs[m], held = r.querySelector(".qpress.qp-err[data-held], .rowerr[data-held]")
        || [...r.querySelectorAll(".rowerr[data-op]")].some((e) => e.dataset.op !== op.id);
      if (mine ? !(mine.op && mine.op !== op.id) : !held) return;
      delete AO.pressErrs[m];
      AO.clearPressErr(r);
      r.querySelectorAll(".rowerr[data-op]").forEach((e) => { if (e.dataset.op !== op.id) delete e.dataset.op; });
    });
  };
  // asks the home after the operations this page waits on: one it no longer knows is ended — with the restart's words
  // where its start time moved
  AO.opsAsk = async function (ids) {
    if (!ids.length) return null;
    const r = await fetch(`/api/ops?ids=${encodeURIComponent(ids.join(","))}`);
    if (!r.ok) return null;
    return r.json();
  };
  let opPoll = null;
  const opPollSoon = () => {
    if (opPoll) return;
    // the stream ends an operation; this ask is the floor beneath it — a stream that dropped the event, or no stream
    opPoll = setTimeout(async () => {
      opPoll = null;
      const ids = Object.keys(opWaiters);
      if (!ids.length) return;
      try {
        const got = await AO.opsAsk(ids);
        if (got) {
          const known = Object.fromEntries((got.ops || []).map((o) => [o.id, o]));
          const kept = opStore.read();
          ids.forEach((i) => {
            const o = known[i], w = opWaiters[i];
            if (!w) return;
            if (o) { if (o.state !== "running") w(opEnded(o)); return; }
            const restarted = kept[i] && kept[i].started && got.started && kept[i].started !== got.started;
            if (restarted) { const e = new Error(AO.OP_RESTART); e.status = 503; e.sent = true; w({ ok: false, value: e }); }
            else w({ ok: true, value: {} });
          });
        }
      } catch (e) { /* asked again below */ }
      if (Object.keys(opWaiters).length) opPollSoon();
    }, 5000);
  };
  // a load: the operations this tab waited on when it went. Running, its row is drawn under way by the home's mark,
  // and the page re-reads when it ends; failed, the rows carry its line; unknown, ended — the restart's words on its
  // row where the home's start time moved
  AO.opsResume = async function () {
    if (typeof document !== "undefined") AO.drawOpBy(document);
    // the lines the home holds, as the page drew them from the rows (a Queue card's as its press line)
    if (document.querySelectorAll) document.querySelectorAll(".mailrow[data-msg] .rowerr[data-op]").forEach((el) => AO.drawHeldErr(el.closest(".mailrow"), el));
    const kept = opStore.read(), ids = Object.keys(kept);
    if (!ids.length) return;
    let got = null;
    try { got = await AO.opsAsk(ids); } catch (e) { return; }
    if (!got) return;
    const known = Object.fromEntries((got.ops || []).map((o) => [o.id, o]));
    let reread = false;
    ids.forEach((i) => {
      const o = known[i], rec = kept[i] || {};
      if (o && o.state === "running") {
        AO.opWait(i, rec.started, rec.msg).then(() => AO.refreshInboxPage && AO.refreshInboxPage(),
          (e) => { AO.toast(e.message); if (AO.refreshInboxPage) AO.refreshInboxPage(); });
        return;
      }
      opStore.drop(i);
      AO.opEndNow();  // found ended, or unknown: the press window counts from this load (TD-3482)
      // ended while the tab was between pages: its counts, and a re-read that waits on them, since this load's rows
      // were read without them
      if (o && o.counts) { AO.rowsAt(o.counts); reread = true; }
      if (!o && rec.started && got.started && rec.started !== got.started) {
        const words = AO.OP_RESTART, atSig = "";  // the press's own signature is gone with the page that made it
        if (rec.msg) AO.pressErrs[rec.msg] = AO.pressErr(words, true, atSig);
        const row = rec.msg ? document.querySelector(`.mailrow[data-msg="${CSS.escape(rec.msg)}"]`) : null;
        if (row) AO.drawPressErr(row, AO.pressErrs[rec.msg]); else AO.toast(AO.OP_RESTART);
      }
    });
    if (reread && typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
  };
  // §4.5 *Focus watches* (TD-2444): the mode fields of the view a Focus page last drew (`drawn`) stand against a view
  // whose mode is older — the events stream can run minutes behind the record, so a page loaded or pressed on meanwhile
  // is sent old deltas — and the rest of that view is drawn as it came. Older is an earlier `mode_at`, or none where
  // the drawn mode has one (a record never flipped); the stamps are whole-second ISO strings, so they order as strings.
  AO.MODE_KEYS = ["unattended", "mode_at", "mode_by", "mode_via", "mode_act", "mode_title", "mode_place", "mode_confirm",
    "mode_line", "taken_over", "taken_lead", "taken_at", "taken_tail", "taken_age", "taken_line", "taken_hover", "own",
    "shell_close", "stop_note", "run_until"];
  AO.modeKept = (v, drawn) => {
    if (!v || !drawn || String(v.mode_at || "") >= String(drawn.mode_at || "")) return v;
    return { ...v, ...Object.fromEntries(AO.MODE_KEYS.map((k) => [k, drawn[k]])) };
  };
  // The mode switch's answer on a Focus page (TD-2444, TD-2567): an answer about this page's session is drawn as a
  // delta would be, unless the page already drew a newer mode, and a mode other than the terminal's re-attaches it at
  // once rather than when the events stream catches up. `page` is the Focus page's own: the view it drew (`drawn`),
  // its draw (`draw`), the terminal's mode (`mode`) and its re-attach in the new mode (`flip`).
  AO.modeAnswerer = (id, page) => (sid, mv) => {
    const lastV = page.drawn();
    if (sid !== id || !lastV) return;
    const v = AO.modeKept({ ...lastV, ...mv }, lastV);
    page.draw(v);
    if (!!v.unattended !== page.mode()) page.flip(!!v.unattended);
  };

  // The Focus composer's **Attach** (§4.5a, TD-002): a pasted image carries the browser's own name
  // for it, `image.png`, every time, so it is named for the moment instead — `paste-20261007-171204.png`.
  AO.attachName = function (f, now) {
    if (f.name && f.name !== "image.png") return f.name;
    const p = (n) => String(n).padStart(2, "0");
    const ext = ((f.type || "").split("/")[1] || "png").replace(/[^a-z0-9]/gi, "") || "png";
    return `paste-${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}.${ext}`;
  };
  // `text` into a textarea at its caret (over its selection), a space either side where the
  // neighbour is not one, the caret left after it.
  AO.insertAtCaret = function (box, text) {
    const v = box.value, a = box.selectionStart ?? v.length, b = box.selectionEnd ?? a;
    const before = v.slice(0, a), after = v.slice(b);
    const ins = (before && !/\s$/.test(before) ? " " : "") + text + (/^\s/.test(after) ? "" : " ");
    box.value = before + ins + after;
    box.selectionStart = box.selectionEnd = before.length + ins.length;
  };

  // The Focus composer's attach wiring (§4.5a *Focus composer*, TD-002), its elements and its upload
  // handed in, so the rules run as themselves under node (TD-370): the picker, a drop on any of
  // `targets` and a paste into `compose` each attach their files one upload at a time, the path each
  // answers inserted at the caret; nothing while `composer` is closed, and a paste carrying
  // `text/plain` is the text's. `upload(f, ctl)` is handed `ctl.progress(pct, last)`, which past a file's
  // first piece makes the label *Attaching <name> · n%* and shows `cancel`, the ✕, until `last`, and
  // `ctl.cancelled()`, true once the ✕ was pressed for this file; an upload that answers no path was
  // cancelled and inserts nothing (TD-478). Answers `attach(files, put)`, the promise of the queue:
  // with `put`, the terminal's paste of a file (TD-479), each path goes to `put` and not to the caret,
  // and the composer need not be open. The folded composer (§4.5a **the bar**, TD-500): `unfold()` opens
  // it before a path goes to its caret, and `mirror`, the bar's own Attach and ✕, says the upload there too.
  // `token()`, where given, is read when a batch is queued and handed to each of its files as `ctl.token`,
  // so an upload can tell the batch's moment from now (the Message dialog closed since, TD-531).
  AO.wireAttach = function ({ button, input, composer, compose, targets, upload, fail, cancel, unfold, mirror, token }) {
    const buttons = [button, ...(mirror ? [mirror.button] : [])];
    const cancels = [cancel, ...(mirror ? [mirror.cancel] : [])].filter(Boolean);
    const labels = buttons.map((b) => b.lastChild), word = labels[0].textContent;
    const say = (t) => labels.forEach((l) => { l.textContent = t; });
    const shut = () => composer.classList.contains("hidden");
    let attaching = Promise.resolve();  // one upload at a time: a drop during a picker's run waits its turn
    let stopNow = () => {};
    const cancelOff = (off) => cancels.forEach((c) => c.classList.toggle("hidden", off));
    for (const c of cancels) c.addEventListener("click", () => { stopNow(); cancelOff(true); });
    async function each(list, put, tok) {
      buttons.forEach((b) => { b.disabled = true; });
      for (const f of list) {
        say(`Attaching ${f.name}…`);
        let stopped = false;
        stopNow = () => { stopped = true; };
        const ctl = {
          // the ✕ goes once only the last piece is left: that one links the file into place, past cancelling
          progress: (pct, last) => { say(`Attaching ${f.name} · ${pct}%`); cancelOff(stopped || !!last); },
          cancelled: () => stopped,
          token: tok,
        };
        try {
          const path = await upload(f, ctl);
          if (path) put ? put(path) : AO.insertAtCaret(compose, path);
        } catch (e) { fail(`Attach failed: ${e.message}`); }
        stopNow = () => {};
        cancelOff(true);
      }
      say(word); buttons.forEach((b) => { b.disabled = !!(b.dataset && b.dataset.refused); });  // a refusal outlives the run
      if (!put) { compose.dispatchEvent(new Event("input")); compose.focus(); }
    }
    function attach(files, put) {
      const list = Array.from(files || []);
      if (!list.length || (!put && shut())) return attaching;
      if (!put && unfold) unfold();
      const tok = token ? token() : undefined;
      attaching = attaching.then(() => each(list, put, tok)).catch((e) => fail(`Attach failed: ${e.message}`));
      return attaching;
    }
    buttons.forEach((b) => b.addEventListener("click", () => input.click()));
    input.addEventListener("change", () => { attach(input.files).finally(() => { input.value = ""; }); });
    for (const el of targets) {
      el.addEventListener("dragover", (e) => { if (!shut() && e.dataTransfer && [...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
      el.addEventListener("drop", (e) => { if (!shut() && e.dataTransfer && e.dataTransfer.files.length) { e.preventDefault(); attach(e.dataTransfer.files); } });
    }
    compose.addEventListener("paste", (e) => {
      const cd = e.clipboardData;
      if (shut() || !cd || !cd.files.length || [...cd.types].includes("text/plain")) return;
      e.preventDefault(); attach(cd.files);
    });
    return attach;
  };

  // §4.5a *Focus composer* **the bar** (TD-491, built by TD-500): what the folded bar reads — the reason
  // nothing can be sent where there is one, else the draft's first words, else the invitation — the
  // page's own (`data-invite`), which on a record with no agent reads *Type a command…* (TD-666).
  AO.barText = function (draft, reason, invite) {
    if (reason) return reason;
    const words = (draft || "").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return invite || "✎ Compose a prompt… (c · or paste / drop a file)";
    const first = words.slice(0, 8).join(" ");
    return `✎ draft · ${first.length > 60 ? first.slice(0, 59) + "…" : first}${words.length > 8 && first.length <= 60 ? "…" : ""}`;
  };
  // The folded Focus's terminal height: from its top to the bar (and the page's foot under it), never
  // under the 360px floor. `top` is the terminal's top in the document, `below` what stands under it.
  AO.termFill = (viewport, top, below) => Math.max(360, Math.floor(viewport - top - below));
  // A disabled control's reason beside it (design §4.5 *Widths*, TD-3166): the stylesheet draws `.offwhy` on a phone or a
  // touch screen, where no `title` is ever read.
  AO.offWhy = (el, why) => { if (!el) return; const t = why || ""; if (el.textContent !== t) el.textContent = t; el.hidden = !t; };
  // ---- the phone's Focus (design §4.5 *Phone layout*, TD-003, built by TD-1299) ----
  // **The narrow query**, the one `focus.html` reads before the first paint and app.css's `html.phonefocus` stands
  // for: a phone upright (720 px and below), or on its side (a coarse pointer under 500 px of height).
  AO.NARROW_Q = "(max-width: 720px), (pointer: coarse) and (max-height: 500px)";
  AO.isNarrow = () => { const c = document.documentElement && document.documentElement.classList; return !!(c && c.contains("phonefocus")); };
  // The query read with no keyboard up: while anything editable has focus the layout stays as it was (a landscape
  // tablet's keyboard shrinks the viewport under `interactive-widget`), and a popped-out window never is narrow.
  AO.narrowNext = (was, matches, popped, editing) => (editing ? !!was : !!matches && !popped);
  // The strip's ▲ n (§4.5a *the strip*): the other records that need you, and the one that has waited longest.
  AO.needsOf = function (rows, here) {
    const need = (rows || []).filter((r) => r && r.id !== here && r.state === "needs-you");
    const t = (r) => { const x = Date.parse(r.since || ""); return isNaN(x) ? Infinity : x; };
    const first = need.slice().sort((a, b) => t(a) - t(b))[0];
    return { n: need.length, first: first ? first.id : null };
  };
  // **The strip's swipe** (§4.5a *the strip*, TD-1301): 40 px, mostly sideways, opens the next record in the
  // switcher's order (a swipe to the left) or the previous one (to the right); none that starts within `SWIPE_EDGE` of
  // the screen's edge, which is the browser's back and forward. The id to open, or null. Pure, for a test.
  AO.SWIPE_MIN = 40; AO.SWIPE_EDGE = 16;
  AO.swipeTarget = function (rows, here, dx, dy, x0, width) {
    if (x0 < AO.SWIPE_EDGE || x0 > width - AO.SWIPE_EDGE) return null;
    if (Math.abs(dx) < AO.SWIPE_MIN || Math.abs(dx) < 2 * Math.abs(dy)) return null;
    const order = AO.switchGroups(rows).flatMap((g) => g.rows.map((r) => r.id));
    const i = order.indexOf(here);
    if (i < 0) return null;
    return order[dx < 0 ? i + 1 : i - 1] || null;
  };
  // …the one finger it reads: the touch that went down alone, found again by its `identifier` at its lift; a gesture
  // a second finger joined is no swipe until every finger has lifted. `end` answers `{dx, dy, x0}` or null.
  AO.swipeTrack = function () {
    let from = null, multi = false;
    return {
      start(e) {
        if (e.touches.length > 1) { multi = true; from = null; return; }
        const t = e.touches[0];
        multi = false; from = { id: t.identifier, x: t.clientX, y: t.clientY };
      },
      move(e) { if (e.touches.length > 1) { multi = true; from = null; } },
      cancel() { from = null; multi = false; },
      end(e) {
        const f = from, t = f && Array.from(e.changedTouches || []).find((x) => x.identifier === f.id);
        if (e.touches.length === 0) { from = null; if (multi) { multi = false; return null; } }
        if (!f || multi || !t) return null;
        from = null;
        return { dx: t.clientX - f.x, dy: t.clientY - f.y, x0: f.x };
      },
    };
  };
  AO.stateClass = (state) => ({ "needs-you": "needs", "stalled?": "stalled" }[state] || state || "");
  // The switcher's groups (§4.5a *the switcher*): the Sessions page's order — *Needs you*, *Working*, *Idle*, then
  // the rest under their own words — each by name. Pure, for a test.
  AO.SWITCH_GROUPS = [["Needs you", ["needs-you"]], ["Working", ["working", "stalled?"]], ["Idle", ["idle"]],
    ["limited", ["limited"]], ["unreachable", ["unreachable"]], ["scheduled", ["scheduled"]], ["exited", ["exited"]], ["closed", ["closed"]]];
  AO.switchGroups = function (rows) {
    const known = new Set(AO.SWITCH_GROUPS.flatMap(([, states]) => states));
    const groups = AO.SWITCH_GROUPS.map(([label, states]) => ({ label, rows: (rows || []).filter((r) => states.includes(r.state)) }));
    groups.push({ label: "other", rows: (rows || []).filter((r) => !known.has(r.state)) });
    for (const g of groups) g.rows.sort((a, b) => String(a.name).localeCompare(String(b.name)));
    return groups.filter((g) => g.rows.length);
  };
  // **A link in the pane, on a phone** (§4.5 *Typing*, §4.6, TD-1299): the touch screen's held modifier. A press
  // held still `LINK_HOLD` ms and lifted opens the link a reader's `hover` recorded while it was held; 10 px of
  // travel (`AO.TOUCH_SLOP`) or a second finger ends it, a sooner lift is a tap, and nothing recorded opens
  // nothing. `record` and `clear` are the readers' `hover` / `leave` callbacks: outside a held press they record
  // nothing, so a mouse's hover never arms a lift. `up` answers the link to open, or null. Pure, for a test.
  AO.LINK_HOLD = 500;
  AO.linkPress = function () {
    let press = null, link = null;
    return {
      down(x, y, t) { press = { x, y, t, dead: false }; link = null; },
      move(x, y) { if (press && Math.hypot(x - press.x, y - press.y) >= AO.TOUCH_SLOP) { press.dead = true; link = null; } },
      cancel() { if (press) press.dead = true; link = null; },
      record(l) { if (press && !press.dead) link = l; },
      clear(l) { if (!l || !link || link.uri === l.uri) link = null; },
      up(t) {
        const p = press, l = link;
        press = null; link = null;
        return p && !p.dead && l && t - p.t >= AO.LINK_HOLD ? l : null;
      },
    };
  };
  // …and the touches that drive it, the TD-986 listeners' events handed in: at the press the page gives its point
  // the `mousemove` a pointer would (`hover(x, y)`, never a button), so the terminal's own link readers hover the
  // cell; at the lift — its default prevented on a phone, so no emulated mouse event, focus or click follows — the
  // recorded link is opened through its reader's own open with an event carrying `ctrlKey` (the held press *is*
  // the modifier), from the lift, a gesture of the person's, never from a timer. `leave()` ends the hover.
  // A pane with any-event mouse tracking on (DECSET 1003, `mouseTrackingMode === "any"`) would hear the hover's
  // `mousemove` as typed escape sequences: there the press hovers nothing and so opens nothing (1000 and 1002
  // report no motion without a button).
  AO.linkTouch = function (rec, { hover, leave, narrow, now, tracking }) {
    let id = null;
    const at = (e) => Array.from(e.targetTouches || []).find((x) => x.identifier === id);
    return {
      start(e) {
        if ((e.targetTouches || []).length !== 1) { rec.cancel(); id = null; return; }
        const t = e.targetTouches[0];
        id = t.identifier;
        if (tracking && tracking()) { rec.cancel(); return; }
        rec.down(t.clientX, t.clientY, now());
        hover(t.clientX, t.clientY);
      },
      move(e) { const t = at(e); if (t) rec.move(t.clientX, t.clientY); },
      end(e) {
        const l = rec.up(now());
        id = null;
        if ((l || narrow()) && e.cancelable) e.preventDefault();  // a phone's tap focuses nothing (§4.6)
        if (l) l.open({ ctrlKey: true, metaKey: false, type: e.type });
        leave();
        return l;
      },
      cancel() { rec.cancel(); id = null; leave(); },
    };
  };
  // The bar's wiring, its elements handed in so it runs under node (TD-500). Opening unfolds the overlay
  // and focuses the box; folding hides it, keeps the draft, redraws the bar and gives the terminal the
  // focus. Neither touches the terminal's box: a resize would make the tool repaint (TD-474).
  AO.wireComposerBar = function ({ bar, text, send, composer, compose, sendBtn, hint, term, toTerm }) {
    const folded = () => composer.classList.contains("folded");
    const redraw = () => {
      const off = !!compose.disabled;
      text.textContent = AO.barText(compose.value, off ? hint.textContent || "nothing can be sent now" : "", (text.dataset || {}).invite);
      text.classList.toggle("draft", !off && !!compose.value.trim());
      text.classList.toggle("off", off);
      send.disabled = off || !!sendBtn.disabled;  // a send that waits holds both Sends (TD-806)
      send.textContent = sendBtn.textContent;
    };
    const open = () => { composer.classList.remove("folded"); bar.classList.add("under"); compose.focus(); };
    // on a phone the fold raises no keyboard: the terminal takes focus only from ⌨ (§4.5 *Phone layout*)
    const fold = () => { composer.classList.add("folded"); bar.classList.remove("under"); redraw(); (toTerm || (() => term.focus()))(); };
    text.addEventListener("click", open);
    send.addEventListener("click", () => { if (compose.value.trim()) sendBtn.click(); else open(); });
    // a paste on the bar: text into the box, opened; a file takes the Attach road, which opens it
    bar.addEventListener("paste", (e) => {
      const cd = e.clipboardData;
      if (!cd || ![...cd.types].includes("text/plain")) return;
      e.preventDefault(); open(); AO.insertAtCaret(compose, cd.getData("text/plain")); compose.dispatchEvent(new Event("input"));
    });
    compose.addEventListener("input", redraw);
    return { open, fold, folded, redraw };
  };

  // §4.10 *A send lands once* (TD-806): the key a page's send carries, minted at the press.
  // `randomUUID` is a secure context's alone, and the page may be served over plain http on a LAN.
  AO.mintKey = function () {
    const c = globalThis.crypto;
    if (c && typeof c.randomUUID === "function") return c.randomUUID();
    const b = new Uint8Array(16);
    if (c && typeof c.getRandomValues === "function") c.getRandomValues(b);
    else for (let i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256);
    return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  };
  // A saved prompt into a box (§4.5 *Saved prompts*, *A press on a row*; TD-3248): the one insert the Saved tab
  // (TD-3249), a pinned prompt's Shift+press or long press and New session's **Saved ▾** share. Nothing while the box
  // is disabled. `unfold()` opens a folded composer first (on a phone, its sheet); the body goes in at the caret, over
  // a selection, the draft around it kept, and the first placeholder in what went in — `<`, a first character that is
  // not white space, any but `<`, `>` and a line end, then `>` — is selected with its brackets, else the caret goes
  // to the end of what went in. The box's `input` event saves the draft as typing does.
  AO.PLACEHOLDER = /<[^\s<>][^<>\n]*>/;
  AO.insertSaved = function (box, body, unfold) {
    if (!box || box.disabled) return false;
    if (unfold) unfold();
    if (box.focus) box.focus();
    const v = box.value || "", a = box.selectionStart ?? v.length, b = box.selectionEnd ?? a;
    box.value = v.slice(0, a) + body + v.slice(b);
    const m = AO.PLACEHOLDER.exec(body);
    if (m) { box.selectionStart = a + m.index; box.selectionEnd = a + m.index + m[0].length; }
    else box.selectionStart = box.selectionEnd = a + body.length;
    if (box.dispatchEvent) box.dispatchEvent(new Event("input"));
    return true;
  };
  // A pinned prompt's press (§4.5a *Focus composer* **pinned prompts**, TD-3248): its own key, and the chip disabled
  // until its send answers, so a repeat press types nothing (TD-806); Send keeps its own hold. Shift+press — or, on a
  // touch screen, a press held `LONG_PRESS_MS` without moving, whose ending click sends nothing — puts the body in
  // the composer through `insert` instead, and does nothing while the composer's box is disabled.
  // The long press opens the composer while the finger is still down, so what is under the finger at its release may
  // be another pinned prompt or Send (the open composer takes the folded bar's place): the click that ends it is
  // swallowed on the document, in the capture phase, whatever it lands on. A new press, or `RELEASE_MS` after the
  // release with no click, disarms it, so no later press is lost.
  AO.LONG_PRESS_MS = 500;
  AO.RELEASE_MS = 700;
  AO.swallowNextClick = function (doc, later, cancel) {
    later = later || setTimeout; cancel = cancel || clearTimeout;
    let timer = null;
    const off = () => {
      if (timer !== null) cancel(timer);
      timer = null;
      doc.removeEventListener("click", eat, true);
      doc.removeEventListener("pointerdown", off, true);
      doc.removeEventListener("pointerup", up, true);
    };
    const eat = (e) => { e.preventDefault(); e.stopPropagation(); if (e.stopImmediatePropagation) e.stopImmediatePropagation(); off(); };
    const up = () => { if (timer === null) timer = later(off, AO.RELEASE_MS); };
    doc.addEventListener("click", eat, true);
    doc.addEventListener("pointerdown", off, true);
    doc.addEventListener("pointerup", up, true);
    return off;
  };
  AO.wireChip = function (b, { compose, post, sent, closed, fail, insert, later, cancel, doc }) {
    later = later || setTimeout; cancel = cancel || clearTimeout; doc = doc || document;
    let timer = null, held = false, x0 = 0, y0 = 0;
    const fill = () => { if (!compose.disabled && insert) insert(b.dataset.text || ""); };
    const stop = () => { if (timer !== null) cancel(timer); timer = null; };
    b.addEventListener("pointerdown", (e) => {
      held = false; stop();
      if (e.pointerType !== "touch") return;
      x0 = e.clientX; y0 = e.clientY;
      timer = later(() => { timer = null; held = true; AO.swallowNextClick(doc, later, cancel); fill(); }, AO.LONG_PRESS_MS);
    });
    b.addEventListener("pointermove", (e) => { if (timer !== null && Math.hypot(e.clientX - x0, e.clientY - y0) > 8) stop(); });
    for (const k of ["pointerup", "pointercancel", "pointerleave"]) b.addEventListener(k, stop);
    b.addEventListener("contextmenu", (e) => { if (held || timer !== null) e.preventDefault(); });
    b.addEventListener("click", async (e) => {
      const text = b.dataset.text || "";
      if (e.shiftKey) { fill(); return; }
      if (compose.disabled) { closed(); return; }
      if (b.disabled) return;
      b.disabled = true;
      try { await AO.timePress("send", (clock) => clock.sent(() => post({ text, key: AO.mintKey() }))); sent(); } catch (err) { fail(err); } finally { b.disabled = false; }
    });
  };
  // How long the composer waits on a send before Send is pressable again under the same key.
  AO.SEND_PAGE_SECONDS = 30;
  AO.SEND_UNCONFIRMED = "not confirmed — Send repeats it safely";
  // A send's answer that leaves its verdict unknown: the UI's 503 (the host agent did not answer), or a
  // forward's *its verdict is unknown* (`_route_act`: the link dropped, or the node did not answer in time).
  AO.sendUnknown = (e) => !!e && (e.status === 503 || /its verdict is unknown/.test(e.message || ""));
  // The composer's Send (§4.5a *Focus composer* **Send**, TD-806), its elements and its post handed in so
  // it runs under node: a press mints a key and holds `{key, text}`; until the send answers Send is
  // disabled and reads *Sending…*, the box left editable. A verdict ends the hold: on success the sent
  // text leaves the box only while the box still begins with it, the draft is rewritten from what is
  // left, and `sent(empty)` is told whether the box is now empty (the bar folds only then); a refusal
  // leaves the box as it is and goes to `fail`. An unknown verdict, or no answer in `SEND_PAGE_SECONDS`,
  // leaves the hold standing with Send pressable and the hint *not confirmed*: a press while the box
  // still begins with the held text sends that text under the same key, any other text is a new send.
  // An answer for a key no longer held changes nothing. `label(l)` and `hint(h)` are for the view's
  // redraw, which must leave *Sending…* and *not confirmed* as the hold set them.
  AO.wireComposerSend = function ({ sendBtn, compose, hint, post, draft, sent, fail, redraw, mint, later, cancel }) {
    mint = mint || AO.mintKey; later = later || setTimeout; cancel = cancel || clearTimeout;
    let hold = null;  // {key, text, open, timer}: `open` once Send is pressable again under the same key
    const label = () => sendBtn.dataset.label || "→ Send";
    const reopen = () => {
      if (!hold || hold.open) return;
      hold.open = true; cancel(hold.timer);
      hold.was = hint.textContent; hint.textContent = AO.SEND_UNCONFIRMED;
      sendBtn.disabled = false; sendBtn.textContent = label(); redraw();
    };
    const end = () => {
      if (hold) cancel(hold.timer);
      if (hold && hold.open && hint.textContent === AO.SEND_UNCONFIRMED) hint.textContent = hold.was;
      hold = null; sendBtn.disabled = false; sendBtn.textContent = label(); redraw();
    };
    async function press() {
      if (hold && !hold.open) return;
      let text = compose.value, key;
      if (hold && compose.value.startsWith(hold.text)) ({ text, key } = hold);
      else { if (!text.trim()) return; key = mint(); }
      if (hold && hold.open && hint.textContent === AO.SEND_UNCONFIRMED) hint.textContent = hold.was;
      hold = { key, text, open: false, timer: null };
      hold.timer = later(reopen, AO.SEND_PAGE_SECONDS * 1000);
      sendBtn.disabled = true; sendBtn.textContent = "Sending…"; redraw();
      try {
        // the press timed from its send to the frame that draws its answer (§4.5 *Responsiveness*, TD-3191)
        await AO.timePress("send", (clock) => clock.sent(() => post({ text, key })));
        if (!hold || hold.key !== key) return;
        end();
        if (compose.value.startsWith(text)) {
          let rest = compose.value.slice(text.length);
          if (rest.startsWith("\n")) rest = rest.slice(1);
          compose.value = rest;
          draft(rest);
        }
        redraw();
        sent(!compose.value);
      } catch (e) {
        if (!hold || hold.key !== key) return;
        if (AO.sendUnknown(e)) reopen(); else end();
        fail(e);
      }
    }
    sendBtn.addEventListener("click", press);
    return {
      press,
      holding: () => !!hold,
      label: (l) => { sendBtn.dataset.label = l; if (!hold || hold.open) sendBtn.textContent = l; },
      // the view's newer hint is kept for the hold's end, so a state that changed under it is not lost
      hint: (h) => { if (!hold || !hold.open) return h; hold.was = h; return AO.SEND_UNCONFIRMED; },
    };
  };

  // The terminal's **Paste** (§4.5a *Copy / Paste*, TD-472): the clipboard as `clip.read()` gives it.
  // An item carrying `text/plain` is the text's, handed to `text`, as before; one carrying no text and
  // a file type (a screenshot: `image/png` first) is handed to `file` as a File named for the moment,
  // for the attach road. A browser without `read()`, or one that refuses it, pastes text alone through
  // `readText()`, and says so when that finds nothing; a clipboard it cannot read at all is a toast.
  // The file type a clipboard's paste takes, of the types it carries: `image/png` first, else the first
  // that is not text; none when it carries only text. Shared by `AO.clipPaste` and `AO.pasteData`.
  AO.clipFileType = (types) => (types.includes("image/png") ? "image/png" : types.find((t) => !t.startsWith("text/")));
  AO.clipPaste = async function (clip, { text, file, toast, now }) {
    const blocked = () => toast("clipboard blocked (needs https or localhost)");
    const plain = async (says) => {
      let t;
      try { t = await clip.readText(); } catch (e) { blocked(); return; }
      if (t) text(t); else if (says) toast("this browser pastes text only");
    };
    if (!clip) { blocked(); return; }
    if (typeof clip.read !== "function") { await plain(true); return; }
    let items;
    try { items = await clip.read(); } catch (e) { await plain(false); return; }
    try {
      for (const it of items || []) {
        if (!(it.types || []).includes("text/plain")) continue;
        const t = await (await it.getType("text/plain")).text();
        if (t) { text(t); return; }
      }
      for (const it of items || []) {
        const type = AO.clipFileType(it.types || []);
        if (!type) continue;
        const blob = await it.getType(type);
        file(new File([blob], AO.attachName({ name: "", type }, now || new Date()), { type }));
        return;
      }
    } catch (e) { blocked(); }
  };

  // The terminal's paste chords — Ctrl+V, Ctrl+Shift+V, Shift+Insert — kept from xterm.js (which reads
  // Ctrl+V as ^V) and left to the browser, which raises its own `paste` event: that event carries the
  // clipboard in `clipboardData` with no prompt, where a script's `clipboard.read()` costs a *Paste*
  // button in Firefox and Safari (TD-523). The keydown is never cancelled — that would cancel the paste.
  // True when the key is a paste chord.
  AO.pasteKey = function (e) {
    if (e.type !== "keydown") return false;
    const v = e.key === "v" || e.key === "V";
    return !!((e.ctrlKey && v && (e.shiftKey || !e.altKey)) || (e.shiftKey && e.key === "Insert"));
  };
  // A browser `paste` event's data, as `AO.clipPaste` reads a clipboard: non-empty `text/plain` is the
  // text's, handed to `text`; else a file (`AO.clipFileType`'s pick) is handed to `file`. True when it
  // took one.
  AO.pasteData = function (cd, { text, file }) {
    if (!cd) return false;
    const t = [...(cd.types || [])].includes("text/plain") ? cd.getData("text/plain") : "";
    if (t) { text(t); return true; }
    const files = Array.from(cd.files || []);
    const type = AO.clipFileType(files.map((f) => f.type || ""));
    const f = type && files.find((f) => f.type === type);
    if (!f) return false;
    file(f);
    return true;
  };
  // The terminal's paste event, caught on `el` (the terminal's box) in the capture phase, before
  // xterm.js's textarea pastes it itself (TD-520's doubling): read-only first, then `AO.pasteData`.
  AO.wireTermPaste = function (el, { readOnly, text, file, toast }) {
    el.addEventListener("paste", (e) => {
      e.preventDefault(); e.stopPropagation();
      if (readOnly()) { toast("watching: paste is off — Take over to type"); return; }
      AO.pasteData(e.clipboardData, { text, file });
    }, true);
  };

  // One file up the attach road in pieces (§4.4 *Attachment drop*, TD-478): sliced by `piece` (the
  // host agent's `paths.ATTACH_PIECE_BYTES`, served on the Attach button) and sent in order through
  // `post(fields)`, which answers the route's JSON. The first piece carries `total`; the host agent
  // answers an `upload` id while more is to come, and each later piece names it and its `offset`,
  // the bytes it has. `progress(pct, last)` after each middle piece, `last` when only the final piece is
  // left; `cancelled()` is asked before each
  // later piece, and true sends `{upload, cancel}` and answers null. A refusal or a broken answer
  // cancels what is half up and throws, so no `.part` waits for the hour's sweep. Answers the path.
  AO.uploadPieces = async function (f, { name, piece, post, progress, cancelled }) {
    const total = f.size;
    let upload = "", offset = 0;
    const drop = async () => { if (upload) { try { await post({ upload, cancel: "1" }); } catch (_) { /* the sweep has it */ } } };
    for (;;) {
      if (upload && cancelled()) { await drop(); return null; }
      const end = Math.min(total, offset + piece);
      let got;
      try {
        got = await post({ ...(upload ? { upload, offset } : { total }), name, file: f.slice(offset, end) });
      } catch (e) { await drop(); throw e; }
      if (got && got.path) return got.path;
      if (!got || !got.upload || !(got.bytes > offset)) { await drop(); throw new Error("the host agent answered no path"); }
      upload = got.upload; offset = got.bytes;
      progress(Math.floor((offset * 100) / total), total - offset <= piece);
    }
  };
  // Each file in pieces of `piece` bytes to `url`, a refusal thrown in the host agent's words. With
  // `held`, the Add entry form's draft (TD-630): every piece carries `held.draft` — `""` until an answer
  // names the token, which is kept there for every later piece and file.
  const postPieces = (url, piece, held) => (f, ctl) => AO.uploadPieces(f, {
    name: AO.attachName(f, new Date()), piece: piece || 2 * 1024 * 1024,
    progress: ctl.progress, cancelled: ctl.cancelled,
    post: async ({ file, name, ...fields }) => {
      const fd = new FormData();
      if (held) fd.append("draft", held.draft);
      for (const [k, v] of Object.entries(fields)) fd.append(k, String(v));
      if (file) fd.append("file", file, name);
      const r = await fetch(url, { method: "POST", body: fd });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      const got = await r.json();
      if (held && got && got.draft) held.draft = got.draft;
      return got;
    },
  });
  // The upload `AO.wireAttach` is handed, for session `id`: to `/api/sessions/<id>/attach`. One road
  // shared by the Focus composer and the Message and Reply dialog (§4.5a, TD-530): the file lands under
  // `id`'s `attachments/`, whichever page sent it.
  AO.attachUpload = (id, piece) => postPieces(`/api/sessions/${encodeURIComponent(id)}/attach`, piece);
  // The Add entry form's (§4.5a *Add entry form: Attach / drop / paste*, TD-633): to `/api/entry/attach`,
  // into the draft folder `held.draft` names at the home (§4.4 *The Add entry form's draft*).
  AO.draftUpload = (held, piece) => postPieces("/api/entry/attach", piece, held);

  // ---- Pop out (design §4.5 screen 2 *Pop out*, §4.5a **Pop out** / **Focus** / **title**, TD-046) ----
  // A session's Focus in its own browser window, for the OS window switcher. Client-side only:
  // nothing about a window is written to the record. The window is named for the session, so a
  // second press finds it by name and raises it instead of opening another.
  AO.popName = (id) => `ao-focus-${id}`;
  // §4.2 *Unseen* (TD-1228): the look is a Focus the person can see — never the page's load, never a
  // background tab. The returned function takes each record the page renders, and `send` (the `seen`
  // action) goes when the record is unseen and `doc` is visible, and on every switch back to it while the
  // last record rendered is unseen. A page under automation (`nav.webdriver`: headless Chromium under Playwright,
  // a live check's read, the smoke) is never the person: it sends nothing (TD-3314)
  AO.unseenLook = function (doc, send, nav = typeof navigator === "undefined" ? null : navigator) {
    if (nav && nav.webdriver) return () => {};
    let last = null;
    const look = () => { if (last && last.unseen && doc.visibilityState === "visible") send(); };
    doc.addEventListener("visibilitychange", look);
    return (v) => { last = v || last; look(); };
  };
  // `<name> · <state>`, ` · unseen` after it while the record carries the unseen mark (TD-1228), `▲ ` in front
  // while it needs the person: the switcher's one line. Working on its own reads the view's `own_work`
  // (`working · 1 shell`), never `own_slot`, which carries the shell's command (TD-1502).
  AO.focusTitle = (v) => `${v.state === "needs-you" ? "▲ " : ""}${v.name} · ${v.own_work || v.state_label || v.state}${v.unseen ? " · unseen" : ""}`;
  // §4.5 *A tab's icon* (TD-1155): the tab's tile follows the state its title says, from the URLs the
  // page's icon link carries (`data-icons`, read once); none, or a class with no URL, leaves it as it is.
  // Working on its own (the view's `own_work`) takes `own`'s outlined tile where the link has it (TD-1502).
  // §4.5 *A tab's icon* (TD-2372): while the record is unseen and the page is not visible, the tile's `-unseen`
  // twin, with the dot, where the link has one; a visible page is the look, so it never draws the dot
  let focusIcons;
  let focusGone = false;  // the record is gone: its window keeps what its gone path drew (`AO.focusIconLook`)
  AO.focusIcon = (v) => {
    const link = document.querySelector("link[rel=icon]");
    if (!link) return;
    if (focusIcons === undefined) {
      try { focusIcons = JSON.parse(link.dataset.icons || "null") || null; } catch (e) { focusIcons = null; }
    }
    if (!focusIcons) return;
    const key = v.own_work && focusIcons.own ? "own" : v.state_class;
    const twin = v.unseen && document.visibilityState !== "visible" ? focusIcons[`${key}-unseen`] : null;
    const url = twin || focusIcons[key];
    if (url) link.href = url;
  };
  // The icon's draw kept with the page's visibility (§4.5 *A tab's icon*, TD-2372), in `AO.unseenLook`'s shape:
  // the returned function keeps the record it is given and draws it through `draw` at once, and every
  // `visibilitychange` on `doc` draws the last one again, so the dot goes on the switch back without waiting
  // for the delta and comes on going hidden while the record is unseen; nothing once the record is gone
  AO.focusIconLook = function (doc, draw) {
    let last = null;
    doc.addEventListener("visibilitychange", () => { if (last && !focusGone) draw(last); });
    return (v) => { last = v; draw(v); };
  };
  // The window's size and position are the person's, remembered per session in this browser; the
  // default fits a 100-column terminal beside the 320px side column (13px mono is ~7.8px a column).
  AO.popFeatures = function (saved) {
    const w = saved && saved.w > 200 ? saved.w : Math.round(100 * 7.8) + 320 + 14 + 40 + 30;
    const h = saved && saved.h > 200 ? saved.h : 860;
    let f = `popup,width=${w},height=${h}`;
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) f += `,left=${saved.x},top=${saved.y}`;
    return f;
  };
  AO.popOut = function (id) {
    const name = AO.popName(id);
    // An empty URL finds a window of that name without reloading it; a new one comes back blank and
    // is sent to the session's chromeless Focus.
    const w = window.open("", name, AO.popFeatures(store.get(`win.${id}`, null)));
    if (!w) { AO.toast("the browser blocked the window — allow pop-ups for this page", false, null, false, true); return; }
    let blank = true;
    // a window of that name showing another origin cannot be read: it is not our Focus, so send it there
    try { blank = !w.location.pathname.startsWith("/focus/"); } catch (e) { blank = true; }
    if (blank) w.location.href = `/focus/${encodeURIComponent(id)}?window=1`;
    try { w.focus(); } catch (e) { /* the browser decides */ }
  };
  // §4.5a *Focus: Open shell here* (TD-577): the shell's Focus opens beside the page it was pressed on,
  // never over it — a tab, or a window as Pop out opens one (`asWindow`: Shift, or pressed in a popped-out
  // window). The tab is opened here, in the press, before the RPC: a browser allows one only inside the
  // click. It reads *opening a shell in <dir>…* until the create answers, then goes to the shell's Focus —
  // the shell already open there when the answer says `reused` (TD-810); a refused create leaves it open,
  // reading the refusal and *close this tab*, and throws, so the press's own error path says it too.
  AO.shellHere = async function (id, dir, asWindow) {
    const what = asWindow ? "window" : "tab";
    const w = asWindow ? window.open("", "", AO.popFeatures(null)) : window.open("", "_blank");
    if (!w) { AO.toast(`the browser blocked the ${what} — allow pop-ups for this page`, false, null, false, true); return null; }
    const line = `opening a shell in ${dir || "this session's directory"}…`;
    try { w.document.title = line; w.document.body.textContent = line; } catch (e) { /* a placeholder only */ }
    let res;
    try { res = await AO.act(id, "shell-here"); } catch (e) {
      const said = `${e.message} — close this ${what}`;
      try { w.document.title = said; w.document.body.textContent = said; } catch (e2) { /* a placeholder only */ }
      throw e;
    }
    if (!res || !res.id) { try { w.close(); } catch (e) { /* gone already */ } return res; }
    if (res.reused) AO.toast("your shell here was already open — opened it", true);
    if (asWindow) w.name = AO.popName(res.id);
    w.location.href = `/focus/${encodeURIComponent(res.id)}${asWindow ? "?window=1" : ""}`;
    return res;
  };
  // Which sessions this browser holds popped out: each popped window says so on a channel between
  // this browser's own tabs, and answers when a tab asks. Another browser, or a phone, knows nothing
  // and opens Focus as it does (§4.5 *Pop out*).
  // Opened by the pages that use it (the Org, a popped Focus), not at load: every page loads this file.
  let popChanOpen;
  function popChan() {
    if (popChanOpen !== undefined) return popChanOpen;
    popChanOpen = typeof BroadcastChannel === "function" ? new BroadcastChannel("ao-popped") : null;
    if (popChanOpen) {
      popChanOpen.onmessage = (m) => {
        const d = m.data || {};
        if (d.open) AO.popped.add(d.open);
        if (d.closed) AO.popped.delete(d.closed);
        if (d.open || d.closed) AO.markPopped();
        if (d.who && AO.poppedId) popChanOpen.postMessage({ open: AO.poppedId });
      };
    }
    return popChanOpen;
  }
  AO.popped = new Set();
  // Relabel every card Focus link whose session is popped out here: *Focus window*, and back.
  AO.markPopped = function (root) {
    $$("a[data-focus]", root).forEach((a) => {
      const on = AO.popped.has(a.dataset.focus);
      if (!a.dataset.label) a.dataset.label = a.textContent;
      a.textContent = on ? `${a.dataset.label} window` : a.dataset.label;
      a.classList.toggle("popped", on);
    });
  };
  // A plain click on *Focus window* raises the window; a modifier or a middle click stays the
  // browser's, a new tab with the full page (§4.5a **Focus**).
  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("a[data-focus]");
    if (!a || !AO.popped.has(a.dataset.focus)) return;
    if (ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    AO.popOut(a.dataset.focus);
  });

  // §4.5 *Browser mechanics* *The top bar is held* (TD-1187, built by TD-1192): sticky on every page (the CSS),
  // and on a phone away while the page scrolls down, back on a scroll up. The rules, first match wins, every
  // threshold strict: held (keyboard focus in the bar, or + New ▾ open) or within the bar's height of the top
  // (4 px of slack for a jittery scroll) — shown; shown, a scroll down of more than 4 px since the bar last came or
  // went sends it away; away, a scroll up of more than 4 px brings it back. `y` is clamped by the caller, so a
  // rubber-band bounce at either end moves nothing.
  AO.barAway = function (anchorY, y, barH, away, held) {
    if (held || y <= barH + 4) return { away: false, anchorY: y };
    if (!away) return y - anchorY > 4 ? { away: true, anchorY: y } : { away: false, anchorY: Math.min(anchorY, y) };
    return anchorY - y > 4 ? { away: false, anchorY: y } : { away: true, anchorY: Math.max(anchorY, y) };
  };
  AO.barDecide = function () {};  // a page without a bar (a popped-out Focus) has nothing to decide
  // the Queue's and a card page's bar follows the scroll while something waits (§4.5 screen 12 *The page holds still*,
  // TD-2117); `--qbarh` is its height, which the scroll padding reads only while it floats
  // Never read inside the draw that floats it (§4.5 *Responsiveness* rule 4, TD-3364): that would lay the page out in
  // the middle of its writes. The bar's resize observer reads it, once the frame has laid the page out (watching the bar
  // afresh as it starts to float makes the observer say its height then); without one, the next frame does. The root's
  // property is written only where the height is another, since writing it restyles the page
  const qbarSized = new WeakMap();
  AO.qbarFloat = function (bar, on) {
    const root = document.documentElement.style, was = bar.classList.contains("qwaits");
    const put = () => {
      if (!bar.classList.contains("qwaits")) return;
      const h = `${bar.offsetHeight}px`;
      if (root.getPropertyValue("--qbarh") !== h) root.setProperty("--qbarh", h);
    };
    bar.classList.toggle("qwaits", on);
    if (!on || was) return;
    if (!window.ResizeObserver) { requestAnimationFrame(put); return; }
    if (qbarSized.has(bar)) qbarSized.get(bar).disconnect(); else qbarSized.set(bar, new window.ResizeObserver(put));
    qbarSized.get(bar).observe(bar);
  };
  // where a card starts to count as in view: under the following bar and its 5 px edge, else the viewport's top
  AO.qbarEdge = (bar) => (bar && bar.classList.contains("qwaits") ? bar.getBoundingClientRect().bottom + 5 : 0);
  // `--barh` follows the bar's height (the scroll padding and every rail's `top` read it); on a wide screen
  // `decide` returns at once, so a window narrowed into a phone's width mid-session is already wired. The same observer
  // fits the readings when the bar's width changes, or the bar is drawn again (a Focus leaving its phone's screen).
  AO.holdBar = function () {
    const bar = $(".topbar");
    if (!bar || !window.matchMedia) return;
    const root = document.documentElement;
    if (window.ResizeObserver) {
      let width = bar.offsetWidth;
      new window.ResizeObserver(() => {
        if (bar.offsetWidth !== width) { width = bar.offsetWidth; AO.fitBar(); }
        root.style.setProperty("--barh", `${bar.offsetHeight}px`);
      }).observe(bar);
    }
    const phone = window.matchMedia(AO.NARROW_Q);  // a phone held either way (§4.5 *Phone layout*)
    let away = false, anchorY = 0;
    const clampedY = () => Math.max(0, Math.min(window.scrollY, root.scrollHeight - window.innerHeight));
    const held = () => {
      const menu = $("#newmenu");
      // keyboard focus only: a tap's focus, which a phone leaves on a tapped button, does not hold the bar
      try { if (bar.querySelector(":focus-visible")) return true; } catch (e) { /* no :focus-visible: none held */ }
      return !!(menu && menu.open);
    };
    const decide = () => {
      if (!phone.matches || AO.isNarrow()) return;  // a phone's Focus draws no bar: the strip is its top (TD-1299)
      const got = AO.barAway(anchorY, clampedY(), bar.offsetHeight, away, held());
      away = got.away; anchorY = got.anchorY;
      bar.classList.toggle("away", away);
    };
    phone.addEventListener("change", () => { away = false; anchorY = clampedY(); bar.classList.remove("away"); });
    window.addEventListener("scroll", decide, { passive: true });
    bar.addEventListener("focusin", decide);
    // during `focusout` the leaving element still matches :focus-visible: read the bar a frame later
    bar.addEventListener("focusout", () => requestAnimationFrame(decide));
    AO.barDecide = decide;
  };

  // §4.5 screen 16 *The rail* (TD-2899): at 1100 px and below (*Widths*) the settings rail is a row that scrolls sideways,
  // faded at an edge with more beyond it; the current page is scrolled into view once, and again when the row's width
  // changes (a window that crosses 1100 px, a tablet turned). The section chips are faded by it too; `AO.sectionIndex`
  // scrolls those
  AO.railFade = function (rail) {
    if (!rail) return;
    const mark = () => {
      const more = rail.scrollWidth - rail.clientWidth;
      rail.classList.toggle("fade-l", more > 1 && rail.scrollLeft > 1);
      rail.classList.toggle("fade-r", more > 1 && rail.scrollLeft < more - 1);
    };
    rail.addEventListener("scroll", mark, { passive: true });
    let wide = 0;
    const show = () => {
      wide = rail.clientWidth;
      const on = rail.querySelector("a.on");
      if (on && rail.scrollWidth > rail.clientWidth) rail.scrollLeft += on.getBoundingClientRect().left - rail.getBoundingClientRect().left - rail.clientWidth / 2 + on.offsetWidth / 2;
      mark();
    };
    // a rail drawn again in place (`AO.drawAgain`) is faded anew: the one it replaced lets go of the window
    const resized = () => {
      if (rail.isConnected === false) return window.removeEventListener?.("resize", resized);
      if (rail.clientWidth === wide) mark(); else show();
    };
    window.addEventListener?.("resize", resized);
    show();
  };

  // A *more ▾* or *Snooze* menu is drawn fixed to the viewport, placed from its summary's rect
  // (TD-121): drawn inside the card, the card's `overflow: hidden` clipped it to a sliver of border.
  // Right-aligned under the summary; above it where the space below is short; kept on screen.
  AO.placeMenu = function (r, w, h, vw, vh) {
    const gap = 4, edge = 8;
    const top = r.bottom + gap + h > vh - edge && r.top - gap - h >= edge ? r.top - gap - h : r.bottom + gap;
    const left = Math.max(edge, Math.min(r.right - w, vw - edge - w));
    return { top: Math.round(top), left: Math.round(left) };
  };
  // `toggle` does not bubble: caught on the way down. Opening one menu folds any other; a scroll
  // anywhere (a terminal's included) or a resize moves an open one with its button.
  const placeMenu = (d) => {
    const m = $(".menu", d), s = $("summary", d);
    if (!m || !s) return;
    const p = AO.placeMenu(s.getBoundingClientRect(), m.offsetWidth, m.offsetHeight, window.innerWidth, window.innerHeight);
    m.style.top = `${p.top}px`; m.style.left = `${p.left}px`;
  };
  document.addEventListener("toggle", (ev) => {
    AO.barDecide();  // + New ▾ opened or shut: the bar is back in place before its menu is placed from it
    const d = ev.target;
    if (!d.matches || !d.matches("details.more[open]")) return;
    $$("details.more[open]").forEach((o) => { if (o !== d) o.open = false; });
    AO.fillMenu(d);  // the last net: a menu opened by any road is filled before it is measured (TD-3299)
    placeMenu(d);
  }, true);
  const placeOpen = () => $$("details.more[open]").forEach(placeMenu);
  // A pop-up menu closes on a press outside it and on `Esc` (§4.5a *every page: a pop-up menu*, TD-1337). The
  // press is caught on the way down, so one in the Focus terminal, which keeps its own mouse events, counts too,
  // and it still does what it pressed; a press inside an open menu or on its own summary is left to the menu.
  // A fold (`details.fold`, a row's *details*) is no menu and stays open. True where a menu was closed.
  AO.menuPress = function (target) {
    const open = $$("details.more[open]").filter((d) => !(target && d.contains(target)));
    open.forEach((d) => { d.open = false; });
    return open.length > 0;
  };
  // `Esc` closes an open menu wherever focus is; focus goes back to its button when it was in the menu or on no
  // control, and is left where it is (a composer, the terminal) otherwise, the key going on to it as well — to
  // the element, never to a page's own `Esc` key (the keys table skips an event marked `aoMenuClosed`).
  AO.menuEsc = function (ev) {
    if (ev.key !== "Escape") return false;
    const open = $$("details.more[open]");
    if (!open.length) return false;
    const at = document.activeElement, home = !at || at === document.body || open.some((d) => d.contains(at));
    open.forEach((d) => { d.open = false; });
    ev.aoMenuClosed = true;  // the page's own `Esc` (Back on a message page) is not also pressed
    const s = home && $("summary", open[0]);
    if (s && s.focus) s.focus();
    return home;
  };
  document.addEventListener("pointerdown", (ev) => { AO.menuPress(ev.target); }, true);
  document.addEventListener("keydown", (ev) => { if (AO.menuEsc(ev)) ev.preventDefault(); }, true);
  // the Queue card's ⋯ (§4.5 screen 12 *Three verbs: ⋯*, §4.5a *Queue card: ⋯*; TD-914): a control of its own —
  // `Enter` opens it (its summary's own press) with focus on its first name, the arrows move among its names,
  // `Esc` closes it and puts focus back on the mark. True where the key was the ⋯'s.
  // A header's or a row's ⋯ is sent as its mark alone (§4.5 *Page loads*: *Each fixed text once a page*, TD-3299):
  // `data-menu` the items it holds in order, with the `data-repo`, `data-ref` and `data-quote` they act on. Filled
  // here from the page's one `<template id="qmenutpl">` (drawn by `queue_row.html`'s own macros), and filled again,
  // the old items dropped, wherever the mark's four values differ from what it was filled from (`data-filled`), so
  // a filled menu acts on what its mark says now; a call on a filled, current menu does nothing. A mark turned off
  // (`aria-disabled`, `AO.qDotsOff`) fills its items turned off. A menu drawn whole has no `data-menu`.
  const MENU_ITEMS = { design: '[data-road="design"]', done: '[data-road="done"]', open: 'a[role="menuitem"]' };
  AO.fillMenu = function (d) {
    const mark = d && d.querySelector && $("summary", d), m = d && $(".menu", d);
    if (!mark || !m || mark.dataset.menu === undefined) return false;
    const { menu, repo = "", ref = "", quote = "" } = mark.dataset;
    const rec = JSON.stringify([menu, repo, ref, quote]);
    if (mark.dataset.filled === rec) return false;
    const tpl = document.getElementById("qmenutpl");
    if (!tpl) return false;
    const off = mark.getAttribute("aria-disabled") === "true";
    // what the page drew in the menu itself stays (a ticket card's moves, TD-3494); the filled items follow it
    const own = [...(m.children || [])].filter((x) => !(x.dataset && x.dataset.lazyitem));
    m.replaceChildren(...own, ...menu.split(",").filter((k) => MENU_ITEMS[k]).map((k) => {
      const x = tpl.content.querySelector(MENU_ITEMS[k]).cloneNode(true);
      if (k === "open") {
        x.setAttribute("href", `/repo/${repo}#${ref}`);
        x.title = `${ref} on the ${repo} Repo page`;
      } else {
        Object.assign(x.dataset, { repo, ref, quote, name: `${repo || "the repo"}'s board` });
      }
      if (off) { x.setAttribute("aria-disabled", "true"); if (x.tagName === "BUTTON") x.disabled = true; }
      x.setAttribute("data-lazyitem", "1");
      return x;
    }));
    mark.dataset.filled = rec;
    return true;
  };
  // every road to an open menu fills it first: a press on the mark and its focus (so `Enter` and `Space`, the
  // `<summary>`'s own toggle, open a filled menu), both caught on the way down
  const fillAt = (ev) => {
    const s = ev.target && ev.target.closest && ev.target.closest("details.qdots > summary");
    if (s) AO.fillMenu(s.parentElement);
  };
  document.addEventListener("pointerdown", fillAt, true);
  // an element's markup as the page drew it (§4.5 *Page loads*: *What the browser adds is not a change*): its HTML
  // with what the browser added left out — a filled menu's items, the fill's record and the place it was put at —
  // so a card's page that compares a re-read with what is drawn never reads a menu opened and closed as a change
  AO.asDrawn = (el) => formOf(drawnClone(el));
  function drawnClone(el) {
    const c = el.cloneNode(true);
    // the `title` that `helps.js`' listener set on a control carrying `data-tip` (TD-3298): a control hovered once is
    // not taken for a changed one
    [c, ...c.querySelectorAll("[data-tip][title]")].filter((x) => x.matches("[data-tip][title]")).forEach((x) => x.removeAttribute("title"));
    // a mail row's first hover (`AO.askItem`, TD-3312): its mark, and each path run it linked back to the text it was
    [c, ...c.querySelectorAll("[data-paths-asked]")].filter((x) => x.matches("[data-paths-asked]")).forEach((x) => x.removeAttribute("data-paths-asked"));
    c.querySelectorAll("a.editor.tpath").forEach((a) => a.replaceWith(a.ownerDocument.createTextNode(a.textContent)));
    // a lazy fold the person opened (`AO.fillFold`, TD-3341): the server draws it closed, its summary alone, so its
    // fill's record, the body the fill put after its summary and its `open` are left out (`AO.reopenFolds` keeps
    // the person's open folds open on a copy a real change swaps in)
    [c, ...c.querySelectorAll("details.fold[data-lazy]")].filter((d) => d.matches("details.fold[data-lazy]")).forEach((d) => {
      d.removeAttribute("data-filled");
      d.removeAttribute("open");
      [...d.childNodes].forEach((x) => { if (x.nodeName !== "SUMMARY") x.remove(); });
    });
    // what the card page's find opened (`AO.findMark`, TD-3761): the server draws it closed, so a re-read after the
    // highlight compares equal and the marked words stay where they are
    [c, ...c.querySelectorAll("[data-findopen]")].filter((x) => x.matches("[data-findopen]")).forEach((x) => {
      x.removeAttribute("data-findopen");
      if (x.matches("details")) { x.removeAttribute("open"); return; }
      x.classList.remove("open");
      const b = x.querySelector(".qsynmore");
      if (b) { b.setAttribute("aria-expanded", "false"); b.textContent = "Show the rest"; }
    });
    [c, ...c.querySelectorAll("summary[data-filled]")].filter((s) => s.matches("summary[data-filled]")).forEach((s) => {
      s.removeAttribute("data-filled");
      const m = s.parentElement && [...s.parentElement.children].find((x) => x.classList.contains("menu"));
      if (m) { [...m.children].filter((x) => x.hasAttribute("data-lazyitem")).forEach((x) => x.remove()); m.removeAttribute("style"); }
    });
    return c;
  }
  // the words the page's clock writes (the one-second tick, `showLocalTimes`) are emptied: they move while a reading
  // stands still. The instant each is written from (`data-since`, `data-deadline`, `data-at`) stays (TD-3398)
  const CLOCKED = ".age[data-since], .timeleft[data-deadline], .countdown[data-deadline], .endsin[data-deadline], .localtime[data-at]";
  function clockless(c) {
    [c, ...c.querySelectorAll(CLOCKED)].filter((x) => x.matches(CLOCKED)).forEach((x) => { x.textContent = ""; x.removeAttribute("data-shown"); });
    return c;
  }
  // the compared form of `c`, a clone (§4.5 *Responsiveness* rule 4, TD-3364): no clock word, and neither of the two
  // things a patch keeps as drawn — a card's place number, and the picks' `qoff` wherever it sits (the call writes the
  // class list again with single spaces, so a node that had it and one that never did read alike)
  const PICKED = ".qcard, .qdline, .qother";
  function formOf(c) {
    clockless(c);
    c.querySelectorAll(".qhead > .qplace").forEach((x) => x.remove());
    // a ticket card's are in its block: emptied, not removed, so a number arriving or leaving still differs
    c.querySelectorAll(".qblock .qplace").forEach((x) => { x.textContent = ""; });
    [c, ...c.querySelectorAll(".qblock.b-waiting[title]")].filter((x) => x.matches(".qblock.b-waiting")).forEach((x) => x.removeAttribute("title"));
    [c, ...c.querySelectorAll(PICKED)].filter((x) => x.matches(PICKED)).forEach((x) => x.classList.remove("qoff"));
    return c.outerHTML;
  }
  // a reading's copy of an element, in its compared form: what the Queue's patch records and compares
  AO.compared = (el) => formOf(el.cloneNode(true));
  // what the person pressed on an element, taken off a clone of the drawn one and of the reading's alike: the `open`
  // of a fold they pressed (`AO.pressedFold`) and a synopsis's **Show the rest**, neither of them a change
  function unpressed(c) {
    [c, ...c.querySelectorAll("details[data-fold]")].filter((d) => d.matches("details[data-fold]") && AO.pressedFold && AO.pressedFold(d.dataset.fold))
      .forEach((d) => d.removeAttribute("open"));
    c.querySelectorAll(".qsynmore").forEach((b) => { b.setAttribute("aria-expanded", "false"); b.textContent = "Show the rest"; });
    return c;
  }
  // whether a reading's copy of an element is the one drawn, what the browser added, its clock wrote and the person
  // pressed left out
  AO.sameDrawn = (el, from) => formOf(unpressed(from.cloneNode(true))) === formOf(unpressed(drawnClone(el)));
  document.addEventListener("focusin", fillAt, true);
  // a menu item the arrow keys can stand on: not disabled, and not a move a touch screen draws on the card instead
  AO.qTakesFocus = (x) => !x.disabled && !(x.matches && x.matches('.qmove:not([data-move="top"])')
    && typeof matchMedia === "function" && matchMedia("(hover: none)").matches);
  AO.qDots = function (ev) {
    const d = ev.target && ev.target.closest && ev.target.closest("details.qdots");
    if (!d || $("summary", d).getAttribute("aria-disabled") === "true") return false;  // a ⋯ turned off while its press is out (TD-1321)
    AO.fillMenu(d);  // its items read below: an unfilled mark would have none, and the arrows would not open it
    const mark = $("summary", d), items = $$('.menu [role="menuitem"]', d).filter(AO.qTakesFocus), at = items.indexOf(document.activeElement);
    if (ev.key === "Escape" && d.open) { d.open = false; mark.focus(); return true; }
    if ((ev.key === "ArrowDown" || ev.key === "ArrowUp") && items.length) {
      if (!d.open) d.open = true;
      const step = ev.key === "ArrowDown" ? 1 : -1;
      items[at < 0 ? (step > 0 ? 0 : items.length - 1) : (at + step + items.length) % items.length].focus();
      return true;
    }
    return false;
  };
  document.addEventListener("keydown", (ev) => { if (AO.qDots(ev)) { ev.preventDefault(); ev.stopPropagation(); } }, true);
  document.addEventListener("toggle", (ev) => {
    const d = ev.target;
    // Enter and Space toggle a `<summary>` natively: a ⋯ turned off while its press is out closes again (TD-1321)
    if (d.matches && d.matches("details.qdots[open]") && $("summary", d).getAttribute("aria-disabled") === "true") { d.open = false; return; }
    if (!d.matches || !d.matches("details.qdots[open]") || document.activeElement !== $("summary", d)) return;
    const first = $$('.menu [role="menuitem"]', d).find(AO.qTakesFocus); if (first) first.focus();
  }, true);
  document.addEventListener("scroll", placeOpen, true);

  // ---- whole on hover (§4.5a **subject**, *suggested answers*; §4.5 *Page loads*, TD-890) ----
  // A line clipped with an ellipsis is whole on hover, and the page sends no `title` repeating its text:
  // the title is set here, on the first hover, and only on a line that is in fact clipped.
  AO.wholeOnHover = (el) => {
    if (!el || el.title || !(el.scrollWidth > el.clientWidth)) return;
    el.title = el.textContent.trim();
  };
  document.addEventListener("mouseover", (ev) => {
    AO.wholeOnHover(ev.target.closest?.(".mailrow .subj, .msgsubj, .btn.answer .alabel"));
  });
  window.addEventListener?.("resize", placeOpen);  // `?.`: the node probes have no real window

  // the editor button (vscode://, or the person's own `open_in:` scheme, design §5): hand the URL to
  // the protocol handler without navigating this tab away (a plain click replaced the Org with a
  // blank page when the handler declined — first-use finding).
  AO.openEditor = function (url, label, quiet) {
    const f = document.createElement("iframe"); f.style.display = "none"; f.src = url;
    document.body.appendChild(f); setTimeout(() => f.remove(), 3000);
    if (!quiet) AO.toast(`opening in ${label || "the editor"}…`, true);
  };
  // A file link is two launches (§4.6 *The press is two launches*, TD-532): the session's folder link
  // as the Session card's button sends it, then the file form, so the file lands in the worktree's
  // window — brought forward when one holds the folder, just opened when none does. The wait covers
  // the protocol handler's turn, not the window's connection (the editor queues a file for a window
  // still connecting), and stays inside the browser's five-second activation window. Both are the
  // person's (`person.file_link`, §5; TD-536), served on the record's `editor`: `first: false` is the
  // file form alone, and `wait` the seconds between, one where unset. One toast for the pair; nothing
  // is remembered between presses.
  AO.FOLDER_WAIT = 1000;
  // Whether a link followed now would still be followed (§4.5 *The page edits no prompt*, TD-3249): the press's
  // activation lasts a few seconds, and a launch after it is one the browser will not make. Where the browser cannot
  // say, it is followed.
  AO.mayFollow = function () {
    const u = globalThis.navigator && navigator.userActivation;
    return !u || !!u.isActive;
  };
  // …the toast in its place: *untitled.md made* with **Open**, the same link, an editor link the click handler opens
  AO.madeToast = function (file, fl) {
    const t = AO.toast(`${file} made`, true, fl && fl.url ? fl.url : null);
    const a = t && t.querySelector ? t.querySelector("a") : null;
    if (a) { a.className = "editor"; a.textContent = " Open"; a.dataset.label = fl.label || ""; }
    return t;
  };
  AO.openFile = function (editor, fileUrl, open) {
    const o = open || AO.openEditor, label = (editor && editor.label) || "the editor";
    if (!(editor && editor.url) || editor.first === false) { o(fileUrl, label); return; }
    const wait = typeof editor.wait === "number" ? editor.wait * 1000 : AO.FOLDER_WAIT;
    o(editor.url, label);
    setTimeout(() => o(fileUrl, label, true), wait);
  };
  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("a.editor");
    if (!a) return;
    ev.preventDefault();
    // a file's link carries its session's folder (the recent files, TD-535): the pair; any other
    // editor link — the Session card's button, a folder — the one launch
    // a path in a transcript's turn (`data-ctrl`, TD-691) opens as the pane's does: on Ctrl or Cmd alone
    if ("ctrl" in a.dataset && !(ev.ctrlKey || ev.metaKey)) return;
    if (a.dataset.folder) AO.openFile({ url: a.dataset.folder, label: a.dataset.label, wait: a.dataset.wait ? Number(a.dataset.wait) : undefined }, a.href);
    else AO.openEditor(a.href, a.dataset.label);
  });

  // design §4.5a **Message** / Focus Inbox **Reply** (§4.10): one composer for both, a <dialog>.
  // Resolves to what to mail, or null on Cancel / an empty body.
  // design §4.5a Focus side panel **Reports** (TD-143, built by TD-150): a record's `progress` as
  // the panel's four groups. A declared claim is *in review* when it has a PR — its own `pr`, or
  // `review_pr` where the record carries its branch's (slice 3) — and *in progress* otherwise; a
  // derived entry never shares a declared one's reference (§9 invariant 10: the upsert refuses it),
  // so there is nothing to fold. Anything not done or dropped is in progress. Pure, for a test.
  AO.reportGroups = function (progress) {
    const g = { progress: [], review: [], done: [], dropped: [] };
    (progress || []).forEach((p) => {
      if (p.status === "done") g.done.push(p);
      else if (p.status === "dropped") g.dropped.push(p);
      else {
        const pr = p.status === "claimed" ? p.review_pr || p.pr : null;
        if (pr) g.review.push({ ...p, review_pr: pr });
        else g.progress.push(p);
      }
    });
    return g;
  };

  // §4.10 *When it is read* (TD-168): the composer's line for a kind, from the addressee's pair
  // (`read_when` on its record's view). Pure, so a test can call it: a reply reads as a note does,
  // and a pair the record did not carry (an older host agent) draws no line at all.
  AO.whenLine = function (pair, kind, reply) {
    const t = (pair || {})[reply || kind === "note" ? "note" : "ask"] || "";
    return t ? `When it is read: ${t}.` : "";
  };

  AO.roleLine = (o) => (!o.reply && o.line ? `Message it about ${o.line}` : "");
  // the composer's *re:* quote as words (TD-296 #4): the closed subset's inline marks — `code`,
  // [text](url), **strong**, *em* — taken off as `render.inline` draws them, so a board line's head
  // reads as the row draws it and not as `**` and backticks; every other character stays
  AO.quoteText = (t) => String(t || "")
    .replace(/(`+)(.+?)\1/g, "$2")
    .replace(/(?<!!)\[([^[\]\n]+)\]\(([^()\s]+)\)/g, "$1")
    .replace(/\*\*(?=\S)(.+?)(?<=\S)\*\*/g, "$1")
    .replace(/(^|[^*\w])\*(?=[^\s*])(.*?[^\s*])\*(?![*\w])/g, "$1$2");
  // §4.5a *Message and Reply dialog: Attach / drop / paste* (TD-530, built by TD-531): the Focus
  // composer's road on `#mailbox`, wired once, for the session the open dialog addresses (`AO.mailTo`).
  // With none — a seat with nobody in it, a board's Reply — the button is hidden, the note says why, and
  // a drop or a paste attaches nothing (the dialog reads as a closed composer). Each path goes in at the
  // caret and nothing is sent until **Mail it**. A batch belongs to the dialog it was given in: once that
  // closes, its file in flight is cancelled, inserts nothing, and the files queued behind it are never
  // sent, to that addressee or the next. `els` are the dialog's parts, handed in so it runs under node.
  AO.mailTo = "";
  AO.wireMailAttach = function (els, upload) {
    const { dlg, button, input, cancel, text, note } = els;
    let opened = 0;
    const attach = AO.wireAttach({
      button, input, compose: text, targets: [dlg], cancel,
      composer: { classList: { contains: () => !AO.mailTo } },
      fail: (m) => AO.toast(m), token: () => opened,
      upload: async (f, ctl) => {
        if (ctl.token !== opened) return null;
        const path = await upload(AO.mailTo)(f, ctl);
        return ctl.token === opened ? path : null;
      },
    });
    // the ✕ of an upload still running is pressed when the dialog closes: its rest is not wanted
    dlg.addEventListener("close", () => { opened++; if (!cancel.classList.contains("hidden")) cancel.click(); });
    return {
      attach,
      open(id) {
        AO.mailTo = id || ""; opened++;
        button.hidden = !AO.mailTo;
        if (note) { if (AO.mailTo) note.removeAttribute("title"); else note.title = "attach needs a session in the seat"; }
      },
    };
  };
  // §4.5a *Add entry form: Attach / drop / paste* (TD-630, built by TD-633): the composer's road on the
  // form's **What**, before any session exists — a drop on the box and an image pasted into it too, each
  // path at the caret. The form's files go to its draft folder at the home (§4.4 *The Add entry form's
  // draft*), its token held while the form is open: `""` until the first file's answer names it, every
  // later piece and file naming it, and each opening a new draft. A batch belongs to the opening it was
  // given in, as the Message dialog's does: once the form closes its file in flight inserts nothing and
  // the rest are never sent. `refuse(words)` refuses Attach in place (a repo whose team runs on a node:
  // *this call does not cross the link*) — the note says the words, a drop or a paste attaches nothing.
  // `draft()` is what a way out hands on, `""` where nothing was attached.
  AO.wireEntryAttach = function (els, upload) {
    const { dlg, button, input, cancel, text, note } = els;
    const hint = note.textContent, tip = button.title;
    let opened = 0, refused = "", held = { draft: "" };
    const attach = AO.wireAttach({
      button, input, compose: text, targets: [text], cancel,
      composer: { classList: { contains: () => !!refused } },
      fail: (m) => AO.toast(m), token: () => opened,
      upload: async (f, ctl) => {
        if (ctl.token !== opened) return null;
        const path = await upload(held)(f, ctl);
        return ctl.token === opened ? path : null;
      },
    });
    dlg.addEventListener("close", () => { opened++; if (!cancel.classList.contains("hidden")) cancel.click(); });
    const refuse = (words) => {
      refused = words || "";
      button.disabled = !!refused; button.title = refused || tip;
      if (button.dataset) { if (refused) button.dataset.refused = "1"; else delete button.dataset.refused; }
      note.textContent = refused || hint;
    };
    return {
      attach, refuse,
      open() { opened++; held = { draft: "" }; refuse(""); },
      draft: () => held.draft,
    };
  };
  let mailAttach = null;
  // §4.5 screen 12 *Three verbs: Answer* (TD-1555): the item an Answer… answers, named from the pressed button —
  // its kind, and on a Queue card the item's *on <ref>* — so the box says which item it writes to.
  // On 2026-11-07 a press meant for a board line landed on another card's ask after a re-read moved the cards,
  // and the box, titled only *Reply to <sender>*, did not show it.
  AO.answerItem = function (b) {
    const row = b && b.closest ? b.closest(".mailrow") : null;
    if (!row) return "";
    const prev = row.previousElementSibling, on = prev && prev.matches && prev.matches(".qon") ? prev.dataset.on || "" : "";
    const act = b.dataset.act || "", kind = row.dataset.kind || "";
    const bk = b.dataset.key || "";  // a line's `board:<key>`, as the board names it
    const what = act.startsWith("board") || kind === "board" ? `the board line${bk ? ` ${bk.startsWith("board:") ? bk : `board:${bk}`}` : ""}`
      : act.startsWith("ledger") || kind === "ledger" ? `the entry ${b.dataset.ref || ""}`.trim()
      : kind ? `the ${kind}` : "";
    return [what, on && !what.includes(on) ? `on ${on}` : ""].filter(Boolean).join(" ");
  };
  // the pressed item's row key (`data-msg`), which a re-read keeps for the same item
  AO.answerRow = (b) => { const row = b && b.closest ? b.closest(".mailrow") : null; return (row && row.dataset.msg) || ""; };
  // words typed for an item whose box a re-read closed (the item left the page), by its row key: offered again
  // when the person opens Answer… on the same item
  AO.keptWords = AO.keptWords || {};
  // the open box's item, while it is open: a re-read that takes the item off the page closes the box, its words
  // kept (TD-1555). A re-read that moves the item, or the cards round it, changes nothing: the box sends what it
  // was opened on
  // `keep`: the key the words are kept by — a board line's `board:<key>`, which outlives its row's id (that names the
  // line's number, so an edit above it changes the id); else the row's own
  AO.composeGone = function (dlg, row, text, keep) {
    if (!row || !dlg.open || document.querySelector(`.mailrow[data-msg="${CSS.escape(row)}"]`)) return false;
    if (text.trim()) AO.keptWords[keep || row] = text;
    dlg.close("gone");
    AO.toast(text.trim() ? "the item changed — your words are kept: Answer… on it again to send them" : "the item changed — the box was closed", false);
    return true;
  };
  // a form's box (§4.5a **<head>…**, TD-1699): sent untouched — only the words it was begun with, and nothing more,
  // are refused here, as the agent refuses them (*<head> needs its words*)
  AO.formFilled = function (text, begun) {
    if (String(text || "").trim() === String(begun || "").trim()) throw new Error(`${String(begun).replace(/:\s*$/, "")} needs its words`);
  };
  // a live look's *Not right* fill hands an entry to the repo's techlead (§4.4 *Decide*, TD-255 slice 3): the decide
  // carries `hand` and the home files it in the same press (TD-3496), its answer `handed: {ok, words}`
  AO.handSaid = (res) => (res && res.handed ? [res.handed.words, !!res.handed.ok] : ["no entry was handed on", false]);
  // §4.5a **card: Switch profile…** (§4.3 *The limit dialog*, TD-2841): the dialog of the profiles a `limited` record can
  // move to, read from the route when it opens — a radio per choice, each with its account, Resume's confirm sentences on
  // a member (`hold`), and the press's refusal where the record has moved on. Resolves the picked key, or null for
  // Cancel, Esc or nothing to pick. Built here, once per press: it is opened from the card, the Inbox and the Queue.
  AO.switchProfile = async function (id, name, hold) {
    let got = { choices: [], why: "", blocked: "" };
    const r = await fetch(`/api/sessions/${encodeURIComponent(id)}/switch_profile`);
    if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
    got = await r.json();
    if (got.blocked) throw new Error(got.blocked);
    const dlg = document.createElement("dialog");
    dlg.className = "card pad maildlg switchprofile";  // the page's dialog look, as Message…'s
    dlg.setAttribute("aria-labelledby", "spttl");
    const form = document.createElement("form");
    form.method = "dialog";
    const h = document.createElement("h3"); h.id = "spttl"; h.textContent = `Switch ${name} to another profile`;
    const say = document.createElement("p"); say.className = "meta";
    say.textContent = "Its process is killed (the worktree kept) and its conversation resumed under the profile you pick: "
      + `the same name and record, its mail with it, attended.${hold ? ` ${hold}` : ""}`;
    form.append(h, say);
    const list = document.createElement("div"); list.className = "spchoices"; list.setAttribute("role", "radiogroup");
    (got.choices || []).forEach((c, i) => {
      const lab = document.createElement("label"); lab.className = "row gap";
      const inp = document.createElement("input"); inp.type = "radio"; inp.name = "spick"; inp.value = c.key; inp.checked = i === 0;
      const span = document.createElement("span"); span.textContent = c.label;
      lab.append(inp, span); list.append(lab);
    });
    if (!(got.choices || []).length) {
      const none = document.createElement("p"); none.className = "st"; none.textContent = got.why || "no other profile to move it to";
      list.append(none);
    }
    const foot = document.createElement("div"); foot.className = "row gap spfoot";
    const go = document.createElement("button"); go.className = "btn sm primary"; go.value = "go"; go.textContent = "Switch";
    go.disabled = !(got.choices || []).length;
    const cancel = document.createElement("button"); cancel.className = "btn sm ghost"; cancel.value = "cancel"; cancel.textContent = "Cancel";
    foot.append(go, cancel);
    form.append(list, foot);
    dlg.append(form);
    document.body.append(dlg);
    return new Promise((resolve) => {
      dlg.addEventListener("close", () => {
        const picked = form.querySelector("input[name=spick]:checked");
        resolve(dlg.returnValue === "go" && picked ? picked.value : null);
        dlg.remove();
      }, { once: true });
      dlg.returnValue = ""; dlg.showModal(); (list.querySelector("input:checked") || cancel).focus();
    });
  };
  // **Something else…** on a ticket card (§4.5a *Queue card, the ticket*, TD-3494): the box opens in the card, under
  // the question and in place of its buttons, bound to its item as the dialog is; it resolves what the dialog does
  AO.composeInline = function (o, row) {
    const bar = row.querySelector(".qabar"), keep = o.keep || o.row;
    const open = row.querySelector(".qsay");
    if (open) { open.querySelector("textarea").focus(); return Promise.resolve(null); }
    const box = document.createElement("form");
    box.className = "qsay";
    const label = document.createElement("label"), text = document.createElement("textarea");
    text.id = `qsay-${o.row}`; label.htmlFor = text.id; label.textContent = "What should happen instead?";
    text.value = o.text || "";
    if (keep && AO.keptWords[keep]) { text.value = AO.keptWords[keep]; delete AO.keptWords[keep]; }
    const foot = document.createElement("div"); foot.className = "row gap";
    const send = document.createElement("button"); send.type = "submit"; send.className = "btn sm primary"; send.textContent = "Send";
    const cancel = document.createElement("button"); cancel.type = "button"; cancel.className = "btn sm ghost"; cancel.textContent = "Cancel";
    foot.append(send, cancel);
    box.append(label, text);
    if (o.foot) { const why = document.createElement("div"); why.className = "st"; why.textContent = o.foot; box.append(why); }
    box.append(foot);
    if (bar) { bar.hidden = true; bar.after(box); } else row.append(box);
    text.focus();
    AO.sayHold();
    return new Promise((resolve) => {
      const close = (got) => {
        if (!got && text.value.trim()) AO.keptWords[keep] = text.value;
        box.remove();
        AO.sayHold();
        if (bar) bar.hidden = false;
        resolve(got);
      };
      cancel.addEventListener("click", () => close(null));
      text.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); close(null); }
        else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); box.requestSubmit(); }
      });
      box.addEventListener("submit", (e) => {
        e.preventDefault();
        if (send.disabled) return;  // the card has left the Queue: Ctrl+Enter sends no more than the button does
        if (text.value.trim() || o.empty) close({ text: text.value, kind: "ask", about: "" });
        else text.focus();
      });
    });
  };
  // **Refresh** cannot be pressed while a box is open, the one in a card among them (§4.5 screen 12)
  AO.sayHold = function () {
    const r = document.querySelector("#qrefresh");
    if (r) r.disabled = !!document.querySelector(AO.qBoxed || ".qsay");
  };
  AO.compose = function (o) {
    const inCard = o.row ? document.querySelector(`.qcard.tkt .mailrow[data-msg="${CSS.escape(o.row)}"]`) : null;
    if (inCard) return AO.composeInline(o, inCard);
    const dlg = $("#mailbox");
    if (!mailAttach && $("#mailattach")) {
      const button = $("#mailattach");
      mailAttach = AO.wireMailAttach(
        { dlg, button, input: $("#mailattachfile"), cancel: $("#mailattachcancel"), text: $("#mailtext"), note: $("#mailnote") },
        (id) => AO.attachUpload(id, Number(button.dataset.piece)),
      );
    }
    if (mailAttach) mailAttach.open(o.id);
    // a Reply names the item it answers, not only the addressee (TD-1555)
    $("#mailtitle").textContent = o.reply ? `Reply to ${o.to}${o.item ? ` · ${o.item}` : ""}` : `Message ${o.to}`;
    $("#mailkindrow").hidden = !!o.reply;
    // §4.8 (TD-171): the role's line, the definition's words as text; a Reply shows none — the
    // sender chose already
    const rl = $("#mailrole");
    if (rl) { rl.textContent = AO.roleLine(o); rl.hidden = !rl.textContent; }
    const q = AO.quoteText(o.quote);
    $("#mailquote").textContent = q ? `re: “${q.length > 160 ? q.slice(0, 160) + "…" : q}”` : "";
    $("#mailkind").value = "ask"; $("#mailabout").value = ""; $("#mailtext").value = o.text || "";  // an ask by default (§4.5a **Message**, 2026-09-25)
    // words a re-read's close kept for this item (TD-1555) come back, once
    const keep = o.keep || o.row;
    if (keep && AO.keptWords[keep]) { $("#mailtext").value = AO.keptWords[keep]; delete AO.keptWords[keep]; }
    // the box's foot (§4.5 screen 6 *A board line's Reply*, TD-1699): which words decide the line, where a Reply can
    const foot = $("#mailfoot");
    if (foot) { foot.textContent = o.foot || ""; foot.hidden = !o.foot; }
    // §4.10 *When it is read* (TD-168): the addressee's pair, from its record's view, never a
    // request; a reply reads as a note does, and switching the kind swaps the sentence
    const when = $("#mailwhen");
    if (when) {
      const show = () => {
        when.textContent = AO.whenLine(o.when, $("#mailkind").value, o.reply); when.hidden = !when.textContent;
      };
      $("#mailkind").onchange = show; show();
    }
    // while the box is open, every swap of the page is checked for its item (TD-1555): one observer, gone with the box
    const watch = o.row && typeof MutationObserver === "function"
      ? new MutationObserver(() => { if (AO.composeGone(dlg, o.row, $("#mailtext").value, keep)) watch.disconnect(); }) : null;
    if (watch) watch.observe(document.body, { childList: true, subtree: true });
    return new Promise((resolve) => {
      dlg.addEventListener("close", () => {
        if (watch) watch.disconnect();
        const text = $("#mailtext").value;
        // `empty`: a send with no words is still a send (Done…'s and Back to design…'s line is optional)
        resolve(dlg.returnValue === "send" && (text.trim() || o.empty) ? { text, kind: $("#mailkind").value, about: $("#mailabout").value.trim() } : null);
      }, { once: true });
      dlg.returnValue = ""; dlg.showModal(); $("#mailtext").focus();
    });
  };

  // design §4.5a **Inbox row: FYI** → **Put on the board** (TD-140): the page's form (`#boardadd`),
  // opened with the row's board and text. Resolves to the agent's answer once the line is on the
  // board, or null on Cancel. A refusal is drawn in the form and leaves it open, so the person can
  // pick another board or fix the date rather than start again from the row.
  // a board row's line text, written once on the row rather than on each of its buttons (TD-738)
  const lineText = (b) => (b.closest(".mailrow") || b).dataset.text || "";
  AO.boardAdd = function (b, onSend, onRefused, clock) {
    const dlg = $("#boardadd");
    if (!dlg) { AO.toast("Put on the board: this page has no form for it"); return Promise.resolve(null); }
    const sel = $("#baboard"), text = $("#batext"), due = $("#badue"), err = $("#baerr"), go = $("#bago");
    err.hidden = true; err.textContent = "";
    if (sel) {
      const want = b.dataset.board || "";
      const opts = [...sel.options].map((o) => o.value).filter(Boolean);
      sel.value = opts.includes(want) ? want : opts.length === 1 ? opts[0] : "";
    }
    // the entry's first paragraph, on one line: a board item is one line (§4.4)
    if (text) text.value = String(b.dataset.text || "").split(/\n\s*\n/)[0].split(/\s+/).filter(Boolean).join(" ");
    if (due) due.value = "";
    dlg.querySelectorAll("[data-bawhen]").forEach((w) => { w.onclick = () => { due.value = boardDue(w.dataset.bawhen); }; });
    return new Promise((resolve) => {
      let done = null;
      // Put it on is the form's one submit, so Enter in the date confirms, and Ctrl+Enter (⌘+Enter)
      // in the text, where a plain Enter adds a line (TD-281); Cancel and Esc close with nothing sent
      if (text) text.onkeydown = (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); dlg.querySelector("form").requestSubmit(); }
      };
      const cancel = $("#bacancel");
      if (cancel) cancel.onclick = () => dlg.close("cancel");
      dlg.querySelector("form").onsubmit = async (ev) => {
        ev.preventDefault();
        if (!go || go.disabled) return;
        // the box's lines joined into the board's one line (§4.4, TD-281)
        const words = text.value.split(/\s+/).filter(Boolean).join(" ");
        const body = { action: "add", msg: b.dataset.msg, board: sel.value, text: words, due: due.value };
        const miss = !body.board ? "pick a board" : !body.text ? "say what is needed" : !body.due ? "give it a Due date" : "";
        if (miss) { err.textContent = miss; err.hidden = false; return; }
        go.disabled = true;
        if (onSend) onSend();  // the row is marked once the form sends (§4.5 screen 6, TD-340)
        try {
          // the row's signature as the rows carry it (TD-3242): a failed write's line on the row says when it moved
          const r0 = b.closest(".mailrow");
          done = await act("person", "board", body, { was: (r0 && r0.dataset.sig) || "", msg: b.dataset.msg || "", clock });
          dlg.close("done");
        } catch (e) {
          err.textContent = `not put on the board: ${e.message}`; err.hidden = false;
          const r = b.closest(".mailrow"); if (r) { AO.unPend(r); delete AO.inflight[r.dataset.msg]; }  // a send again marks it again
          if (onRefused) onRefused();  // the refusal drawn is this send's answer (§4.5 *Responsiveness*, TD-3191)
        } finally { go.disabled = false; }
      };
      dlg.addEventListener("close", () => resolve(done), { once: true });
      dlg.returnValue = ""; dlg.showModal(); (text || dlg).focus();
    });
  };

  // §4.5 screen 6 *A control answers the press* (TD-338, TD-340) and §4.5a **Inbox row: pending**: the
  // verb a pending row shows in place of its age, one table keyed by the control's wire name (a board
  // row's by `board_<its action>`), the wire name itself the fallback; and what a refused press was not
  const PRESS_VERBS = {
    board_done: "checking off…", board_snooze: "snoozing…", board_decide: "deciding…", board_hand: "handing…", board_reply: "sending…",
    board_notright: "deciding…", board_add: "writing…", ledger: "deciding…", ledger_reply: "deciding…", ledger_start: "starting…", snooze: "snoozing…", attention_snooze: "snoozing…",
    dismiss: "dismissing…", identity_ack: "dismissing…", clear_work: "dismissing…",
    clear_mark: "dismissing…", killed_dismiss: "dismissing…", notice_offer: "offering…", notice_dismiss: "dismissing…", pr_hand: "handing over…", unmail: "deleting…", allow: "sending…", deny: "sending…",
    reply: "sending…", answer: "sending…", gowithit: "sending…", notclear: "sending back…", "not-clear": "sending back…", hand_look: "sending…", identity_log: "logging…",
    suspend: "suspending…", promote: "promoting…", ci_rerun: "re-running…", work_start: "starting…", restart: "restarting…",
    resume: "resuming…", "reopen-push": "resuming…", "resume-form": "resuming…", pause: "pausing…",
    "switch-profile": "switching…",  // a `limited` record's Switch profile… (§4.5a, TD-2841)
    mode: "switching…",  // the held row's Hand back (§4.5a *Inbox row: held · mail waiting*, TD-1440)
    // a press with no row (§4.5 screen 6 rule 2, TD-1997): Start now, Kill, Close, Forget, Wrap up, Message
    start: "starting…", kill: "killing…", close: "closing…", remove: "removing…", wrapup: "sending…", message: "sending…",
  };
  const PRESS_NOT = {
    board_done: "checked off", board_snooze: "snoozed", snooze: "snoozed", attention_snooze: "snoozed",
    dismiss: "dismissed", identity_ack: "dismissed", clear_work: "dismissed",
    clear_mark: "dismissed", killed_dismiss: "dismissed", notice_offer: "offered again", notice_dismiss: "dismissed", pr_hand: "handed over", unmail: "deleted", allow: "allowed", deny: "denied",
    gowithit: "sent", notclear: "sent back", identity_log: "logged", restart: "restarted", resume: "resumed", "reopen-push": "resumed",
    "switch-profile": "switched",
  };
  // the presses that take their row away: it leaves as the request leaves (rule 3); a state or board
  // row leaves on any answer but Suspend and a decide, as it did on the answer before
  const PRESS_LEAVES = ["board_done", "board_snooze", "snooze", "attention_snooze", "dismiss", "identity_ack",
    "clear_work", "clear_mark", "killed_dismiss", "notice_offer", "notice_dismiss", "pr_hand", "unmail", "allow", "deny", "gowithit", "notclear", "identity_log", "restart", "resume",
    "reopen-push"];
  AO.pressKey = (action, boardAct) => (action === "board" ? `board_${boardAct || ""}` : action);
  AO.pressVerb = (key) => PRESS_VERBS[key] || key;
  // §4.5 screen 6 rule 2 *A press with no row* (TD-1997): a control in no row is itself marked in the press's frame —
  // off (`aria-disabled`, never `disabled`, which drops keyboard focus), `aria-busy`, its width held and its label giving
  // way to its verb (its own `data-verb`, else the table, else its label with `…`, never the wire name); a badge or a
  // chip keeps its words. The press is held in `AO.inflight` under `press:<wire name>:<target>`, the target the
  // session's id, else (every Queue header shares `data-id="person"`) its repo, ref, card and item, with the one prompt
  // or chip it answers where a session draws several
  AO.pressMarkKey = (b) => {
    const d = b.dataset, act = d.act || "";
    const target = d.id && d.id !== "person" ? d.id : [d.repo, d.ref, d.card, d.item].filter(Boolean).join(":");
    const one = act === "allow" || act === "deny" ? d.call || "" : act === "grants" ? d.grant || ""
      : act === "uncontrol" ? d.who || "" : act === "drop" ? d.ref || "" : "";
    return `press:${act}:${target}${one ? `:${one}` : ""}`;
  };
  AO.pressMarked = (b) => !!b && b.getAttribute?.("aria-disabled") === "true";
  // `keep`: a twin that is a different control under the same key keeps its label too (a time move's Start now)
  AO.markPress = (b, key, keep) => {
    if (!b || b.dataset.pressMark) return;
    AO.qPressDrawn(b);
    b.dataset.pressMark = "1";
    b.setAttribute?.("aria-disabled", "true");
    b.setAttribute?.("aria-busy", "true");
    if (keep || b.classList?.contains("badge") || b.classList?.contains("chip")) return;  // keeps its words
    const label = b.textContent || "";
    b.dataset.pressLabel = label;
    if (b.offsetWidth) b.style.minWidth = `${b.offsetWidth}px`;
    const own = label.trim();
    b.dataset.pressVerb = b.dataset.verb || PRESS_VERBS[key] || (own.endsWith("…") ? own : `${own}…`);
    b.textContent = b.dataset.pressVerb;
  };
  // the mark ends: only what it added comes off, the label put back as it was kept
  AO.unmarkPress = (b) => {
    if (!b || !b.dataset.pressMark) return;
    delete b.dataset.pressMark;
    b.removeAttribute?.("aria-disabled");
    b.removeAttribute?.("aria-busy");
    // a label the page wrote while the press was out (a mode switch's new state) stands: the kept one comes back only
    // over the mark's own verb
    if ("pressLabel" in b.dataset) {
      if (!("pressVerb" in b.dataset) || b.textContent === b.dataset.pressVerb) b.textContent = b.dataset.pressLabel;
      delete b.dataset.pressLabel; b.style.minWidth = "";
    }
    delete b.dataset.pressVerb;
  };
  // a back or forward return draws the page unmarked: a page-moving press left its control marked as the page went
  window.addEventListener?.("pageshow", (ev) => {
    if (ev.persisted) {
      document.querySelectorAll("[data-press-mark]").forEach((b) => AO.unmarkPress(b));
      document.querySelectorAll("[data-press-summary]").forEach((s) => AO.unmarkSummary(s));
    }
  });
  // §4.5 screen 6 rule 2's twins (TD-1997): every control on the page with the press's `data-act` and target is
  // marked with it, and the other half of an Allow/Deny pair — the same call's, never another prompt's
  AO.pressTwinKey = (b) => {
    const k = AO.pressMarkKey(b);
    return k.replace(/^press:(allow|deny):/, "press:allow|deny:");
  };
  // an Allow or Deny with an empty `data-call` keys by the session alone: only its own act is its twin then (`pair`)
  AO.pressTwins = (key, root, pair) => {
    const tk = key.replace(/^press:(allow|deny):/, "press:allow|deny:");
    const r = root || document;
    const all = r.querySelectorAll ? Array.from(r.querySelectorAll("[data-act]")) : [];
    return all.filter((el) => (pair ? AO.pressTwinKey(el) === tk : AO.pressMarkKey(el) === key));
  };
  // a control inside a `details.more` menu puts its verb on the menu's `summary`, kept openable (`aria-busy` only)
  const summaryOf = (el) => {
    const m = el.closest?.("details.more");
    return (m && m.children && Array.from(m.children).find((c) => c.tagName === "SUMMARY")) || null;
  };
  AO.markSummary = (b, verb, f) => {
    const s = summaryOf(b);
    if (s && f && !f.sums.includes(s)) f.sums.push(s);
    if (!s || "pressSummary" in s.dataset) return;
    s.dataset.pressSummary = s.textContent;
    if (s.offsetWidth) s.style.minWidth = `${s.offsetWidth}px`;
    s.setAttribute("aria-busy", "true");
    s.textContent = verb;
  };
  AO.unmarkSummary = (s) => {
    if (!s || !("pressSummary" in s.dataset)) return;
    s.textContent = s.dataset.pressSummary; delete s.dataset.pressSummary;
    s.removeAttribute("aria-busy"); s.style.minWidth = "";
  };
  // the containers a press's effect is drawn in: a session card, a team summary, the Focus page (its Reports' Drop
  // in `#reportsmenu`, which the `repos` event redraws apart from `render()`)
  AO.pressContainer = (el) => {
    for (let n = el; n && n !== document; n = n.parentElement) {
      const id = n.id || "";
      if ((id.startsWith("card-") && n.classList?.contains("card")) || (id.startsWith("tsum-") && n.classList?.contains("tsum"))
        || id === "reportsmenu") return `#${id}`;
    }
    return location.pathname.startsWith("/focus/") ? "focus" : "";
  };
  AO.pressRoot = (sel) => (sel === "focus" ? document : document.getElementById(sel.slice(1)));
  const shownIn = (el, root) => {
    for (let n = el; n && n !== root && n !== document; n = n.parentElement) {
      if (n.hidden || n.classList?.contains("hidden")) return false;
    }
    return true;
  };
  // a control as the page last drew it — its mark's own writes (`aria-*`, the verb in place of the label) never read
  const drawnLabel = (el) => (el.dataset.pressMark && "pressLabel" in el.dataset && el.textContent === el.dataset.pressVerb
    ? el.dataset.pressLabel : el.textContent || "");
  const slotOf = (el) => (el.id ? `#${el.id}`
    : `${el.dataset.act}|${AO.pressMarkKey(el)}|${el.dataset.via || ""}|${el.closest("details.more") ? 1 : 0}`);
  const snapOf = (el, root) => ({
    label: drawnLabel(el).trim(), unattended: el.dataset.unattended || "", on: el.classList.contains("on"),
    off: el.classList.contains("off"), live: !el.disabled && shownIn(el, root),
  });
  const slotted = (els) => {
    const n = {};
    return els.map((el) => { const s = slotOf(el); n[s] = (n[s] || 0) + 1; return [`${s}#${n[s]}`, el]; });
  };
  // the presses whose effect an `/events` delta draws: their mark ends at the first redraw that draws it
  AO.deltaEnded = (b) => {
    const act = b.dataset.act;
    if (["kill", "close", "mode", "allow", "deny", "restart"].includes(act)) return true;
    if (act === "start") return AO.pressContainer(b).startsWith("#card-");
    return ["grants", "uncontrol", "drop"].includes(act) && location.pathname.startsWith("/focus/");
  };
  // a twin that is a different control under the same key: the scheduled Focus page's time badge (`data-ask`) and its
  // Start now (`data-at="now"`) — off and `aria-busy`, its own label kept, so a time move never reads *starting…*
  const otherShape = (el, f) => f.act === "start" && !!el.dataset.ask !== !!f.ask;
  // the press begins: its control and twins marked, the containers they sit in snapshotted before the mark's writes
  AO.pressBegin = (b, key) => {
    const mk = AO.pressMarkKey(b);
    // a press again on a key still out (its controls redrawn unmarked) takes it over: the old one's timer goes
    const old = AO.inflight[mk];
    if (old && old.kind === "press" && old.timer) clearTimeout(old.timer);
    const pair = (b.dataset.act === "allow" || b.dataset.act === "deny") && !!b.dataset.call;
    const twins = AO.pressTwins(mk, null, pair).filter((el) => el !== b);
    const delta = AO.deltaEnded(b);
    const conts = {};
    if (delta) {
      [b, ...twins].forEach((el) => { const c = AO.pressContainer(el); if (c) conts[c] = null; });
      Object.keys(conts).forEach((c) => {
        const root = AO.pressRoot(c);
        conts[c] = Object.fromEntries(slotted(AO.pressTwins(mk, root, pair)).map(([s, el]) => [s, snapOf(el, root)]));
      });
    }
    const menu = b.closest?.("details.more");
    const f = { kind: "press", act: b.dataset.act, pair, inMenu: !!menu, delta, conts, sums: [], answered: false, effect: false, timer: null,
      ask: !!b.dataset.ask };
    AO.inflight[mk] = f;
    const focused = document.activeElement === b;
    AO.markPress(b, key);
    if (menu) {
      AO.markSummary(b, b.dataset.pressVerb || b.textContent, f);
      if (focused) summaryOf(b)?.focus?.({ preventScroll: true });
    }
    // each twin shows its own verb by the same order: its `data-verb`, the table, its own label with `…`
    twins.forEach((el) => AO.markPress(el, el.dataset.act, otherShape(el, f)));
    return mk;
  };
  // the press ends: its key dropped, every control the page draws for it now unmarked, its menu's summary back
  AO.pressEnd = (mk) => {
    const f = AO.inflight[mk];
    if (!f || f.kind !== "press") return;
    if (f.timer) clearTimeout(f.timer);
    delete AO.inflight[mk];
    AO.pressTwins(mk, null, f.pair).forEach((el) => AO.unmarkPress(el));
    f.sums.forEach((s) => AO.unmarkSummary(s));  // its menu's summary, though the entry itself has gone
  };
  // the answer: a refusal, or a press that is not delta-ended, ends the mark here; a delta-ended one ends now if a
  // redraw since the press drew its effect, else at the first one after, or 5 s on
  AO.pressAnswered = (mk, refused) => {
    const f = AO.inflight[mk];
    if (!f || f.kind !== "press") return;
    f.answered = true;
    const gone = f.delta && Object.keys(f.conts).length && Object.keys(f.conts).every((c) => !AO.pressRoot(c));
    if (refused || !f.delta || f.effect || gone) { AO.pressEnd(mk); return; }
    f.timer = setTimeout(() => AO.pressEnd(mk), 5000);
  };
  // did this redraw draw the press's effect? Read against the press's snapshot of the container, each control
  // matched again by its slot, before the re-mark refreshes the kept label
  const effectIn = (f, snap, root, mk) => {
    const now = Object.fromEntries(slotted(AO.pressTwins(mk, root, f.pair)));
    return Object.entries(snap).some(([slot, was]) => {
      const el = now[slot];
      if (f.act === "grants") return !!el && el.classList.contains("off") !== was.off;
      if (f.act === "mode") {
        return !el || !shownIn(el, root) || drawnLabel(el).trim() !== was.label
          || (el.dataset.unattended || "") !== was.unattended || el.classList.contains("on") !== was.on;
      }
      return was.live && (!el || el.disabled || !shownIn(el, root));
    });
  };
  // §4.5 screen 6 rule 2 (TD-1997): after a swap that can redraw a marked control, every press in flight marks its
  // controls under `root` again, and a delta-ended press whose container this is reads whether the redraw drew its
  // effect. A held container taken off the page ends its press.
  AO.remarkPresses = (root) => {
    if (!root) return;
    if (Object.keys(AO.starts).length) AO.drawStarts();  // a redrawn card or list takes its start's line again
    const sel = root === document ? "focus" : root.id ? `#${root.id}` : "";  // a root of no id only re-marks
    Object.entries(AO.inflight).forEach(([mk, f]) => {
      if (!f || f.kind !== "press") return;
      if (f.delta && sel && f.conts[sel] && !f.effect) {
        if (effectIn(f, f.conts[sel], root, mk)) {
          if (f.answered) { AO.pressEnd(mk); return; }
          f.effect = true;
        }
      }
      if (f.delta && Object.keys(f.conts).length && Object.keys(f.conts).every((c) => !AO.pressRoot(c))) {
        AO.pressEnd(mk); return;
      }
      AO.pressTwins(mk, root, f.pair).forEach((el) => {
        // a control whose text the delta has just written takes that text as its kept label, then the verb again
        if (el.dataset.pressMark && "pressLabel" in el.dataset && el.textContent !== el.dataset.pressVerb) {
          el.dataset.pressLabel = el.textContent;
          el.textContent = el.dataset.pressVerb;
          return;
        }
        AO.markPress(el, el.dataset.act, otherShape(el, f));
        // a redrawn menu whose entry was the pressed control carries the verb on its summary again
        if (f.inMenu && el.dataset.act === f.act && el.closest?.("details.more")) AO.markSummary(el, el.dataset.pressVerb || el.textContent, f);
      });
    });
  };
  // a refused press by entry id, until that row's next press or a reload (TD-340): its words, whether anything may
  // have been sent (`sent`), the item's bar as drawn when pressed (`was`) and whether a re-read has drawn it otherwise
  // since (`changed`) — §4.5 screen 12 *A press is never left stranded*, case *refused* (TD-1843)
  AO.pressErrs = {};
  // `op`: the operation the refusal ended, where it was one (TD-3193) — the page's copy gives way to the rows' line
  // of that operation alone
  AO.pressErr = (words, sent, was, op) => ({ words, sent: !!sent, was: was || "", changed: false, op: op || "" });
  // whether a refused request may still have reached the home: no answer at all, or a verdict unknown (TD-806)
  AO.maySent = (e) => !e || !e.status || e.status === 503;
  // what a re-read may change on an item: its bar's controls and its press line, its ages aside
  AO.itemSig = (row) => (row ? [...row.querySelectorAll(".qabar button, .qabar a, .qabar summary, .qpress:not(.qp-err)")]
    .map((n) => `${n.dataset.act || ""}:${n.disabled ? "off" : ""}:${n.textContent.replace(/\b(\d+\s*[a-z]*\s+ago|just now)\b/gi, "#").replace(/\d+/g, "#").replace(/\s+/g, " ").trim()}`).join("|") : "");
  // the refused press line's words: the stored words, the client's prefix kept, a capital first; *Nothing was sent.*
  // only where the press wrote nothing; *It now reads as above…* once a re-read drew the item otherwise
  AO.pressErrLine = (err) => {
    const w = String(err.words || "").trim(), s = w.charAt(0).toUpperCase() + w.slice(1);
    // a line the home holds (TD-3193) says *press again* only where the row still draws an answer
    const again = err.answers === false ? "It now reads as above." : "It now reads as above; press again to answer it.";
    return [/[.?!]$/.test(s) ? s : `${s}.`, err.sent ? "" : "Nothing was sent.", err.changed ? again : "",
      err.by ? `Pressed by ${err.by}.` : ""].filter(Boolean).join(" ");
  };
  // the line the home holds for a failed operation (§4.4 *A press is an operation*, TD-3193), as the rows drew it
  AO.heldErr = (el) => ({ words: el.dataset.words || "", sent: el.dataset.sent === "1", was: "", changed: el.dataset.changed === "1",
    answers: el.dataset.answers === "1", op: el.dataset.op,
    by: AO.opMine(el.dataset.op) ? "" : el.dataset.actor === "person" ? "you, on another page" : el.dataset.actor || "" });
  // a refusal on its row: on a Queue card's item with a bar, its press line (red, replacing the item's other press
  // line while it stands); anywhere else, the row's error line as before. A failed operation's line another page
  // pressed (`op`, not this tab's), the one the home holds, is marked `data-held`: drawn on no row the reading no longer
  // holds (*gone* hides it, as the CSS says). A refusal of this tab's own press, answered at once or by its operation's
  // end, is the page's and stays on a gone row; either ends at its target's next operation (`AO.opEndsLines`, TD-3199)
  AO.drawPressErr = function (row, err) {
    if (!row || !err) return;
    const er = row.querySelector(".rowerr"), bar = row.querySelector(".qabar");
    const mark = (el) => { if (err.op && !AO.opMine(err.op)) el.dataset.held = "1"; else delete el.dataset.held; };
    if (!bar || !row.closest(".qcard")) { if (er) { er.textContent = err.words; er.hidden = false; mark(er); } return; }
    if (er) { er.textContent = ""; er.hidden = true; }
    let line = row.querySelector(".qpress.qp-err");
    if (!line) {
      line = document.createElement("div"); line.className = "qpress qp-stalled qp-err"; line.setAttribute("role", "alert");
      const at = row.querySelector(".qpress:not(.qp-err)") || bar;
      at.parentNode.insertBefore(line, at);
    }
    row.querySelectorAll(".qpress:not(.qp-err)").forEach((p) => { p.hidden = true; });
    line.dataset.words = err.words; line.dataset.sent = err.sent ? "1" : ""; mark(line);
    line.textContent = AO.pressErrLine(err);
  };
  // a line the home holds, drawn: on a Queue card's item as its red press line; elsewhere the rows' words stand, with
  // *by <name>* where another page pressed
  AO.drawHeldErr = function (row, el) {
    const err = AO.heldErr(el);
    if (row.querySelector(".qabar") && row.closest(".qcard")) { AO.drawPressErr(row, err); return; }
    el.hidden = false; if (AO.opMine(err.op)) delete el.dataset.held; else el.dataset.held = "1";
    el.textContent = AO.pressErrLine(err);
  };
  // a load asks after its operations once the page is drawn (TD-3193): no timer, and nothing asked with none kept
  if (typeof document !== "undefined" && document.addEventListener) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => { AO.opsResume(); });
    else AO.opsResume();
  }
  // a press's drawing marks its Queue card (§4.5 *Responsiveness* rule 4, TD-3364): the card is then no reading's copy,
  // so the next patch that draws it drops what it recorded of it and swaps it. A card's page keeps no record: there the
  // mark is the validator's, whose re-read sends none while it stands (TD-3481)
  AO.qPressDrawn = function (node) {
    const c = node && node.closest ? node.closest(".qcard[data-card]") : null;
    if (c && c.closest(".qgroup")) c.dataset.pressdrawn = "1";
  };
  AO.clearPressErr = function (row) {
    if (!row) return;
    AO.qPressDrawn(row);
    const er = row.querySelector(".rowerr"); if (er) { er.hidden = true; er.textContent = ""; }
    row.querySelectorAll(".qpress.qp-err").forEach((l) => l.remove());
    row.querySelectorAll(".qpress[hidden]").forEach((p) => { p.hidden = false; });
  };
  // the presses still in flight, by entry id: a poll's swap must not draw back a row the press took
  // away, nor draw one that stays as pressable, while its request is out (review of #1144)
  AO.inflight = {};
  AO.markPending = function (row, verb) {
    if (row.classList.contains("pending")) return;  // a form sent twice: the row is marked once
    AO.qPressDrawn(row);
    row.classList.add("pending");
    row.setAttribute("aria-busy", "true");
    row.querySelectorAll("button, .btn").forEach((x) => { if (!x.disabled) { x.disabled = true; x.dataset.pressoff = "1"; } });
    const age = row.querySelector(".st.age, [data-slot], .mhead .meta");  // its age, or a board row's due words
    if (age) { age.dataset.was = age.textContent; age.dataset.wasSince = age.dataset.since || ""; delete age.dataset.since; age.textContent = verb; }
  };
  AO.unPend = function (row) {  // a row the press left in place, once its answer is in and nothing redrew it
    row.classList.remove("pending");
    row.removeAttribute("aria-busy");
    row.querySelectorAll("[data-pressoff]").forEach((x) => { x.disabled = false; delete x.dataset.pressoff; });
    const age = row.querySelector("[data-was]");
    if (age) { age.textContent = age.dataset.was; if (age.dataset.wasSince) age.dataset.since = age.dataset.wasSince; delete age.dataset.was; delete age.dataset.wasSince; }
  };
  // §4.5 screen 6 rule 4 (TD-1316, built by TD-1321): a press that writes origin draws its result on the press. A
  // board line's decide keeps its row, not dimmed: its answers and Go with it give way to *decided: <answer> —
  // landing on the board…*, its other controls off until the answer; a board Reply draws its words as the row's
  // newest reply line. Each drawn node carries `data-drawn`, each node it hid `data-drawnhid`, so a refusal undoes
  // exactly what was drawn, and a re-read's fresh row is drawn again from `AO.inflight` (`AO.redraw`)
  AO.today = () => { const d = new Date(), p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };
  AO.drawOff = function (row) {
    AO.qPressDrawn(row);
    row.querySelectorAll("button, .btn").forEach((x) => { if (!x.disabled && !x.closest("[data-drawnhid]")) { x.disabled = true; x.dataset.pressoff = "1"; } });
  };
  AO.drawOn = function (row) { row.querySelectorAll("[data-pressoff]").forEach((x) => { x.disabled = false; delete x.dataset.pressoff; }); };
  // where a drawn line goes: after the row's reply lines, before what the template draws after them
  const drawSlot = (row) => row.querySelector(".st.decided, .st.stale, .st.waitingon, .qabar, .sugg, .mfoot");  // a card's item: before its answer bar (TD-1842)
  AO.drawDecided = function (row, text) {
    AO.qPressDrawn(row);
    let line = row.querySelector(".st.decided[data-drawn]");
    if (!line) {
      line = document.createElement("div"); line.className = "st decided"; line.dataset.drawn = "1";
      const at = drawSlot(row);
      if (at) at.before(line); else row.querySelector(".rowerr")?.before(line);
      row.querySelectorAll(".sugg, .boardgo").forEach((x) => { if (!x.hidden) { x.hidden = true; x.dataset.drawnhid = "1"; } });
    }
    line.textContent = text;
  };
  AO.drawReply = function (row, text) {
    AO.qPressDrawn(row);
    let line = row.querySelector(".st.boardreply[data-drawn]");
    if (!line) {
      line = document.createElement("div"); line.className = "st boardreply"; line.dataset.drawn = "1";
      const last = [...row.querySelectorAll(".st.boardreply")].pop(), at = drawSlot(row);
      if (last) last.after(line); else if (at) at.before(line); else row.querySelector(".rowerr")?.before(line);
    }
    line.textContent = text;  // the words as text: the server's own line renders them through md()
  };
  AO.unDraw = function (row) {  // a refusal: the row as it was, pressable
    row.querySelectorAll("[data-drawn]").forEach((x) => x.remove());
    row.querySelectorAll("[data-drawnhid]").forEach((x) => { x.hidden = false; delete x.dataset.drawnhid; });
    AO.drawOn(row);
  };
  // a fresh row a re-read drew while a rule 4 press is out, or within its minute after the answer: drawn again,
  // once — a row that already draws the result from the board is left as the board says (TD-1321)
  // a line marked Not clear that still takes its answers (TD-3455) shows the Not clear, not the press
  const showsPress = (row, f) => (f.kind === "decided" ? !!row.querySelector(".st.decided:not([data-drawn])") && !row.querySelector(".st.reanswer")
    : f.kind === "reply" ? row.querySelectorAll(".st.boardreply:not([data-drawn])").length > f.replies : false);
  AO.redraw = function (row, f) {
    if (showsPress(row, f)) return false;
    if (f.kind === "decided") AO.drawDecided(row, f.text);
    else if (f.kind === "reply") AO.drawReply(row, f.text);
    else return true;
    if (f.out) AO.drawOff(row);
    return true;
  };
  // a Queue card's ⋯ (TD-1321 slice 2): **Done…** / **Back to design…** from a row's ⋯ (`.qrow[data-qid]`) or the
  // header's (`.qhead[data-qid]`) has no `.mailrow`; its target's state cell says what the press is doing, a state
  // word not dimmed — inserted just before the ⋯ where the target drew none — and its ⋯ is off until the answer
  // the target's own ⋯, never an item's drawn in the header's Decide or Do (a `.mailrow`)
  AO.qDotsOf = (t) => $$("details.qdots", t).find((d) => !d.closest(".mailrow") && d.closest(".qrow[data-qid], .qhead[data-qid]") === t);
  AO.qDotsOff = function (d, off) {
    const mark = $("summary", d);
    if (off) { d.open = false; mark.setAttribute("aria-disabled", "true"); mark.tabIndex = -1; } else { mark.removeAttribute("aria-disabled"); mark.removeAttribute("tabindex"); }
    $$('.menu [role="menuitem"]', d).forEach((x) => {
      if (off) x.setAttribute("aria-disabled", "true"); else x.removeAttribute("aria-disabled");
      if (x.tagName === "BUTTON") x.disabled = off;
    });
  };
  AO.drawQState = function (t, text, off) {
    const d = AO.qDotsOf(t);
    if (!d) return;
    AO.qPressDrawn(t);
    let s = [...d.parentElement.children].find((x) => x.classList.contains("qstate"));
    if (!s) { s = document.createElement("span"); s.dataset.drawn = "1"; d.before(s); }
    else if (!s.dataset.drawn && s.dataset.was === undefined) { s.dataset.was = s.textContent; s.dataset.wascls = s.className; }
    s.className = "qstate s-pressed"; s.textContent = text;
    AO.qDotsOff(d, off);
  };
  AO.unDrawQState = function (t) {  // a refusal: the state cell as the page drew it, the ⋯ on
    const d = AO.qDotsOf(t);
    if (!d) return;
    [...d.parentElement.children].filter((x) => x.classList.contains("qstate")).forEach((s) => {
      if (s.dataset.drawn) s.remove();
      else if (s.dataset.was !== undefined) { s.textContent = s.dataset.was; s.className = s.dataset.wascls; delete s.dataset.was; delete s.dataset.wascls; }
    });
    AO.qDotsOff(d, false);
  };
  // `qrow:<qid>` / `qhead:<qid>`, so a state kept for a row is never drawn on the header, nor the other way
  AO.qKey = (t) => `${t.classList.contains("qhead") ? "qhead" : "qrow"}:${t.dataset.qid}`;
  AO.qFind = (k) => { const i = k.indexOf(":"); return document.querySelector(`.${k.slice(0, i)}[data-qid="${CSS.escape(k.slice(i + 1))}"]`); };
  // §4.5 screen 6 rule 4 *A Queue card's own state follows the press* (TD-1436, built by TD-1461): a press that takes an
  // item out of a card's Decide or Do block takes one off that block's number in the pill and the heading in the
  // press's frame; a pill left with neither drops, and the card is drawn plain unless its ledger status is itself
  // *needs you* (`data-lneed`), which keeps its look and draws *Needs you* where the pill was. The keep,
  // `AO.inflight["qcard:<id>"]`, holds the items' own keys per block and the card as drawn before the first press.
  // `pill()`'s format (`queue_row.html`), mirrored: *Decide n · Do n*, a nought part left out with its ` · `
  AO.qPillText = (d, n) => [d ? `Decide ${d}` : "", n ? `Do ${n}` : ""].filter(Boolean).join(" · ");
  const Q_BLOCKS = ["decide", "do"];
  // §4.5 screen 12 *The Queue's words: Counts in words* (TD-1809): a heading's count in words, the twin of
  // `queue_row.html`'s `count_words` macro (a test holds the two to the same output) — *One* for 1, the digit for 2
  // and more, the zero form where a press empties a Decide or Do block; "" at 0 for the Read fold and its lines
  const Q_COUNT_WORDS = {
    decide: ["No decision left for you", "One decision for you", " decisions for you"],
    do: ["Nothing left for you to do", "One thing for you to do", " things for you to do"],
    read: ["", "One to read", " to read"],
    answered: ["", "One answered for you", " answered for you"],
    waiting: ["", "One waiting on them", " waiting on them"],
    fyi: ["", "One for your information", " for your information"],
  };
  AO.qCountWords = (block, n) => {
    const t = Q_COUNT_WORDS[block], k = Number(n) || 0;
    return k <= 0 ? t[0] : k === 1 ? t[1] : `${k}${t[2]}`;
  };
  const qBlock = (card, b) => [...card.querySelectorAll(".qsec[data-sec]")].find((s) => s.dataset.sec === b && s.closest(".qcard") === card) || null;
  const qHeadLine = (card) => card.querySelector(".qhead .qright");
  // the card as drawn: the pill's numbers, each block's heading number, its status, edge and look
  const qTktBlock = (card) => [...card.children].find((x) => x.classList.contains("qblock"));
  const qTktCount = (card, b) => card.querySelectorAll(`.qsec[data-sec="${b}"] .mailrow[data-msg]`).length;
  const qTktLook = (card) => card.className.split(/\s+/).filter((c) => /^(edge-|st-|b-)/.test(c) || c === "wants");
  // a ticket card after the person's press (§4.5 screen 12 *After an answer*): while something on it still asks, its
  // block as it was; with nothing left, the next row of the block's table, which the server sent (`data-after`)
  const qTktDraw = (card, rec) => {
    const was = rec.was, left = Q_BLOCKS.reduce((k, b) => k + Math.max(0, was[b] - (rec.keys[b] || []).length), 0);
    const block = qTktBlock(card);
    AO.qPressDrawn(card);
    qTktLook(card).forEach((c) => card.classList.remove(c));
    if (left || card.dataset.lneed !== undefined) {
      if (block) block.outerHTML = was.block;
      was.cls.forEach((c) => card.classList.add(c));
      card.dataset.status = was.status;
      return;
    }
    let next = {};
    try { next = JSON.parse(card.dataset.after || "{}"); } catch (e) { next = {}; }
    card.classList.add("b-" + (next.css || "answered"), "edge-ended");
    card.dataset.status = "";
    if (!block) return;
    block.className = "qblock b-" + (next.css || "answered");
    block.querySelectorAll("small").forEach((x) => x.remove());
    const word = block.querySelector(".qbword");
    if (word) { word.classList.remove("qplace"); word.textContent = next.word || "Answered"; }
  };
  AO.qcardRead = function (card) {
    if (card.classList && card.classList.contains("tkt")) {
      const b = qTktBlock(card);
      return { tkt: true, decide: qTktCount(card, "decide"), do: qTktCount(card, "do"), block: b ? b.outerHTML : "",
        status: card.dataset.status || "", cls: qTktLook(card), hd: {} };
    }
    const pill = card.querySelector(".qwpill"), t = pill ? pill.textContent : "";
    const num = (re) => { const m = re.exec(t); return m ? Number(m[1]) : 0; };
    const hd = {};
    Q_BLOCKS.forEach((b) => {
      // the heading's number is its `data-n`, never its words (TD-1809)
      const s = qBlock(card, b), h = s && s.querySelector(".qsech span[data-n]");
      if (h) hd[b] = Number(h.dataset.n) || 0;
    });
    return { decide: num(/Decide (\d+)/), do: num(/Do (\d+)/), hd, status: card.dataset.status || "",
      cls: card.className.split(/\s+/).filter((c) => /^(edge-|st-)/.test(c) || c === "wants") };
  };
  // each block's heading, its number less the keys the keep holds in it
  const qHeadings = (card, rec) => Q_BLOCKS.forEach((b) => {
    const s = qBlock(card, b), h = s && s.querySelector(".qsech span[data-n]");
    if (!h || rec.was.hd[b] === undefined) return;
    const k = Math.max(0, rec.was.hd[b] - (rec.keys[b] || []).length);
    h.textContent = AO.qCountWords(b, k); h.dataset.n = String(k);
  });
  // a card's look, drawn from another copy of it: its status, director flag and ledger need, its status, edge and
  // `wants` classes, and no child — the status word, the pill and a *stalled* link are the header's right part's
  // (§4.5 *Responsiveness* rule 4 *A card patched unit by unit takes its look, not its word*, TD-3364)
  AO.qLook = function (el, r) {
    ["status", "director", "lneed", "after", "entries", "notes"].forEach((k) => { if (r.dataset[k] !== undefined) el.dataset[k] = r.dataset[k]; else delete el.dataset[k]; });
    const look = (c) => c.className.split(/\s+/).filter((x) => /^(edge-|st-|b-)/.test(x) || x === "wants");
    look(el).forEach((c) => el.classList.remove(c));
    look(r).forEach((c) => el.classList.add(c));
  };
  // the card drawn from its record less the keys the keep holds
  AO.qcardDraw = function (card, rec) {
    if (card.classList.contains("qstep")) {  // a grouped steps' line: it has no head to redraw; its need goes (TD-3497)
      AO.qPressDrawn(card);
      card.dataset.status = Q_BLOCKS.some((b) => rec.keys[b].length) ? "" : rec.was.status;
      return;
    }
    if (rec.was.tkt) return qTktDraw(card, rec);
    const off = (b) => (rec.keys[b] || []).length, was = rec.was;
    const d = Math.max(0, was.decide - off("decide")), n = Math.max(0, was.do - off("do"));
    AO.qPressDrawn(card);
    qHeadings(card, rec);
    let pill = card.querySelector(".qwpill");
    const said = card.querySelector(".qstatus[data-qdrawn]"), lneed = card.dataset.lneed !== undefined;
    if (d || n) {
      if (!pill) {
        pill = document.createElement("span"); pill.className = "qstatus needsyou qwpill";
        pill.setAttribute("title", "what on this card waits on you: Decide and Do items");
        const line = qHeadLine(card), first = line && line.querySelector(".qstatus");
        if (said) said.before(pill); else if (first) first.before(pill); else if (line) line.appendChild(pill);
      }
      pill.textContent = AO.qPillText(d, n);
      if (said) said.remove();
      // the look, the edge and the status back from the record
      card.className.split(/\s+/).filter((c) => /^(edge-|st-)/.test(c) || c === "wants").forEach((c) => card.classList.remove(c));
      was.cls.forEach((c) => card.classList.add(c));
      card.dataset.status = was.status;
      return;
    }
    if (pill) {
      if (lneed && !said) {
        const s = document.createElement("span"); s.className = "qstatus needsyou"; s.dataset.qdrawn = "1"; s.textContent = "Needs you";
        pill.before(s);
      }
      pill.remove();
    }
    if (lneed) return;  // the card's ledger need keeps its look: only the re-read can tell it is met
    // drawn plain: its edge the group's, as `card_edge` orders it, and no status word
    const g = (card.className.match(/\bg-([\w-]+)/) || [])[1];
    card.className.split(/\s+/).filter((c) => /^edge-/.test(c)).forEach((c) => card.classList.remove(c));
    card.classList.remove("st-needs-you", "wants");
    card.classList.add(g === "waiting" ? "edge-waiting" : g === "in_progress" ? "edge-working" : "edge-ended");
    card.dataset.status = "";
  };
  const qRecount = () => { if (typeof AO.qRecount === "function") AO.qRecount(); };
  // a ticket card's ⋯ draws an item's other controls as proxies: the press is the control's own, in its row
  if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("click", (e) => {
    const p = e.target && e.target.closest ? e.target.closest(".qproxy[data-px]") : null;
    const card = p && p.closest(".qcard");
    const row = card && card.querySelector(`.mailrow[data-msg="${CSS.escape(p.dataset.pxMsg)}"]`);
    const x = row && row.querySelector(`[data-px="${p.dataset.px}"]:not(.qproxy)`);
    if (!x) return;
    const menu = p.closest("details");
    if (menu) menu.open = false;
    x.click();
  });
  // a ticket card's ⋯ menus after a patch (TD-3494): a patch swaps an item's row, or the header, from a reading whose
  // card may hold other questions than the drawn one, so each menu's proxies are rebuilt from the rows it stands for.
  // A boxed question's ⋯ is its row's; the header's is the unboxed one's. A *gone* row has none; a menu already
  // right is left as it is
  AO.qTktMenus = function (card) {
    const want = (rows) => rows.filter((r) => !r.classList.contains("qgone")).flatMap((r) =>
      [...r.querySelectorAll("[data-px]:not(.qproxy)")].map((x) =>
        ({ msg: r.dataset.msg, n: x.dataset.px, label: x.dataset.pxl || "", title: x.getAttribute("title") || "" })));
    const key = (x) => [x.msg, x.n, x.label, x.title].join("\n");
    const drawn = (b) => ({ msg: b.dataset.pxMsg, n: b.dataset.px, label: b.textContent.trim(), title: b.getAttribute("title") || "" });
    const set = (dots, rows) => {
      const menu = dots && dots.querySelector(":scope > .menu"), mark = dots && dots.querySelector(":scope > summary");
      if (!menu || !mark) return;
      const next = want(rows), had = [...menu.querySelectorAll(":scope > .qproxy")];
      if (JSON.stringify(next.map(key)) === JSON.stringify(had.map((b) => key(drawn(b))))) return;
      had.forEach((b) => b.remove());
      menu.prepend(...next.map((x) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "qproxy"; b.setAttribute("role", "menuitem");
        b.dataset.pxMsg = x.msg; b.dataset.px = x.n; b.textContent = x.label;
        if (x.title) b.title = x.title;
        return b;
      }));
      let own = [];
      try { own = JSON.parse(mark.dataset.own || "[]"); } catch (e) { own = []; }
      const names = [...next.map((x) => x.label), ...own];
      mark.title = names.join(" · "); mark.setAttribute("aria-label", `more: ${names.join(", ")}`);
      dots.hidden = !names.length;
    };
    card.querySelectorAll(".qask.boxed").forEach((q) => set(q.querySelector(":scope > details.qdots"), [...q.querySelectorAll(".mailrow[data-msg]")]));
    set(card.querySelector(":scope > .qhead .qright > details.qdots"), [...card.querySelectorAll(".qask:not(.boxed) .mailrow[data-msg]")]);
  };
  // **Go now**'s held builds as the button drew them (`data-builds`, §4.4 *Go now lifts the design and its builds*,
  // TD-2027): every lift press sends them, an empty list under a plain **Lift the hold**
  const liftBuilds = (d) => String((d && d.builds) || "").split(",").map((x) => x.trim()).filter(Boolean);
  // the toast's words for a lift that landed: the design and the builds the home lifted with it (`builds`)
  const liftedWords = (ref, res) => (res && Array.isArray(res.builds) && res.builds.length
    ? `holds lifted on ${ref} and its builds ${res.builds.join(", ")}` : `hold lifted on ${ref}`);
  // the press (called before the row leaves): the row's block and card, the key taken off; null where it takes nothing
  AO.qcardOff = function (row, key) {
    const sec = row && key ? row.closest(".qsec[data-sec]") : null, card = sec && sec.closest(".qcard");
    if (!card || !Q_BLOCKS.includes(sec.dataset.sec) || !card.dataset.card) return null;
    const k = `qcard:${card.dataset.card}`;
    const rec = AO.inflight[k] || (AO.inflight[k] = { kind: "qcard", keys: { decide: [], do: [] }, was: AO.qcardRead(card) });
    if (!rec.keys[sec.dataset.sec].includes(key)) rec.keys[sec.dataset.sec].push(key);
    AO.qcardDraw(card, rec);
    qRecount();
    return k;
  };
  // a refusal: that press's key out of every card's keep, each card redrawn from its record less the keys still held
  AO.qcardBack = function (key) {
    Object.keys(AO.inflight).filter((k) => k.startsWith("qcard:")).forEach((k) => {
      const rec = AO.inflight[k];
      if (!Q_BLOCKS.some((b) => rec.keys[b].includes(key))) return;
      Q_BLOCKS.forEach((b) => { rec.keys[b] = rec.keys[b].filter((x) => x !== key); });
      const card = document.querySelector(`.qcard[data-card="${CSS.escape(k.slice(6))}"]`);
      if (card) AO.qcardDraw(card, rec);
      if (!Q_BLOCKS.some((b) => rec.keys[b].length)) delete AO.inflight[k];
    });
    qRecount();
  };
  // a key is live while the item's own keep is: present, within its minute, and — a board line drawn decided or
  // replied — while the reading's row does not already draw the result from the board (nothing is written on it)
  const qKept = (key) => { const f = AO.inflight[key]; return !!f && !(f.until && Date.now() > f.until); };
  const qKeyLive = (key, row) => qKept(key) && !showsPress(row, AO.inflight[key]);
  // the person's own press, on the Queue and a card's page: an item (`m:<its id>`) still in its keep, or that a card's
  // keep names, is never *gone*…
  const qKeepNames = (id) => Object.keys(AO.inflight).some((x) => x.startsWith("qcard:") && Q_BLOCKS.some((b) => AO.inflight[x].keys[b].includes(id)));
  AO.qOwn = (k) => k.startsWith("m:") && (!!AO.inflight[k.slice(2)] || qKeepNames(k.slice(2)));
  // …and one the reading holds and the drawn copy does not is no arrival while that keep is live: past its minute the
  // press never landed, so the bar counts the item and Refresh draws it (§4.5 *Responsiveness* rule 4, TD-3364)
  AO.qOwnLive = (k) => k.startsWith("m:") && (AO.inflight[k.slice(2)] ? qKept(k.slice(2)) : qKeepNames(k.slice(2)));
  // whether an item of the card's keep is still kept by its own; a keep with none is let go
  AO.qcardKept = function (id) {
    const k = `qcard:${id}`, rec = AO.inflight[k];
    if (!rec) return false;
    if (Q_BLOCKS.some((b) => rec.keys[b].some(qKept))) return true;
    delete AO.inflight[k];
    return false;
  };
  // whether a press's keep is live: an item's (or a press's) with no `until` or before it, a card's by the items it
  // names (§4.5 *Responsiveness* rule 4: a re-read then asks for a body, TD-3481)
  AO.keepLive = () => Object.keys(AO.inflight).some((k) => (k.startsWith("qcard:")
    ? Q_BLOCKS.some((b) => AO.inflight[k].keys[b].some(qKept)) : qKept(k)));
  // a re-read: each card's keep renewed from `reading`'s card, never the drawn one, whose numbers already have the press
  // off, and the card drawn from it, so drawing it twice over one reading is drawing it once. `drew` the cards this
  // draw drew, each *whole* (swapped from the reading) or *units* (patched unit by unit), or none for every card drawn
  // whole: a card passed over keeps its keep, and a keep whose card is drawn nowhere is let go
  AO.qcardReapply = function (root, reading, drew) {
    if (!root || !reading) return;
    Object.keys(AO.inflight).filter((k) => k.startsWith("qcard:")).forEach((k) => {
      const rec = AO.inflight[k], sel = `.qcard[data-card="${CSS.escape(k.slice(6))}"]`;
      const card = root.querySelector(sel);
      if (!card) { delete AO.inflight[k]; return; }
      const r = reading.querySelector(sel);
      if (!r || (drew && !drew.has(card))) return;
      const rowIn = (c, b, key) => { const s = qBlock(c, b); return (s && [...s.querySelectorAll(".mailrow[data-msg]")].find((x) => x.dataset.msg === key)) || null; };
      const keys = { decide: [], do: [] }, was = AO.qcardRead(r), units = !!drew && drew.get(card) === "units";
      const hd = AO.qcardRead(card).hd;
      Q_BLOCKS.forEach((b) => {
        let lapsed = 0;
        rec.keys[b].forEach((key) => {
          const row = rowIn(r, b, key);
          if (row && qKeyLive(key, row)) keys[b].push(key);
          else if (row && rowIn(card, b, key)) lapsed++;  // never landed, its row still drawn: counted again
        });
        // a heading is in no unit, so a card patched unit by unit still draws its number less the press's
        if (units) { if (hd[b] === undefined) delete was.hd[b]; else was.hd[b] = hd[b] + keys[b].length + lapsed; }
      });
      rec.keys = keys; rec.was = was;
      if (Q_BLOCKS.some((b) => keys[b].length)) { AO.qcardDraw(card, rec); return; }
      qHeadings(card, rec);
      delete AO.inflight[k];
    });
  };

  // §4.5 *Responsiveness*, *How it is known* (TD-3191): each press is timed by the page and its figures sent to the
  // UI by a beacon — the press to the frame that marks it (`mark_ms`) and to the frame that draws its answer
  // (`answer_ms`, what the budget counts), by control (its wire name, `AO.pressKey`; a press outside the click
  // handler by its own, `AO.timePress`). The press is the moment it is sent — the click, or for one that asks first
  // (a prompt, a composer, a confirm) the ask's answer — so a person's time at the ask is no figure, and a press that
  // never sends (an ask dismissed) sends none. Each send is a press: one sent again after its answer (a dialog that
  // stays open on a refusal) is timed afresh. A frame does not run in a hidden tab, so a press the tab was hidden at
  // any point of sends nothing: its figures would be the person's time away.
  const frame = (f) => (typeof requestAnimationFrame === "function" ? requestAnimationFrame(f) : setTimeout(f, 0));
  const hiddenNow = () => typeof document !== "undefined" && document.visibilityState === "hidden";
  AO.pressBeacon = (fig) => {
    try {
      if (typeof navigator !== "undefined" && navigator.sendBeacon) {
        navigator.sendBeacon("/api/timing", new Blob([JSON.stringify(fig)], { type: "application/json" }));
      }
    } catch (e) { /* the figures fail nothing */ }
  };
  AO.pressClock = () => ({ control: "", t0: 0, mark: null, refused: false, moving: false, hidden: false, drawn: false, seen: null,
    running: null, gone: null });
  const pressEnd = (clock) => {
    if (clock.seen && typeof document !== "undefined" && document.removeEventListener) document.removeEventListener("visibilitychange", clock.seen);
    clock.seen = null;
  };
  AO.pressSent = (clock, control) => {
    if (!clock) return;
    if (clock.control && !clock.drawn) return;  // a re-mark before the answer is the same press
    pressEnd(clock);
    Object.assign(clock, { control, t0: performance.now(), mark: null, refused: false, hidden: hiddenNow(), drawn: false,
      running: null, gone: null });
    clock.seen = () => { if (hiddenNow()) clock.hidden = true; };
    if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("visibilitychange", clock.seen);
    const t0 = clock.t0;
    frame(() => { if (clock.t0 === t0 && clock.mark === null) clock.mark = performance.now() - t0; });
  };
  // the press's answer is drawn now: timed in the frame that draws it (at once, for an answer that moves the page
  // away), and sent; a later call for the same send changes nothing, so a press's second write (a hand-on after its
  // decide) is no part of its figure
  AO.pressDrawn = (clock, { refused, moving } = {}) => {
    if (!clock || !clock.control || clock.drawn) return;
    clock.drawn = true;
    if (refused !== undefined) clock.refused = !!refused;
    if (moving !== undefined) clock.moving = !!moving;
    const { control, t0, refused: no } = clock;
    // a press answered *running* (TD-3242): its answer was the frame that drew its verb under way, and this one, its
    // operation's end, is the third figure
    const ran = clock.running;
    if (clock.gone) { unsent.delete(clock.gone); clock.gone = null; }
    const send = () => {
      if (clock.t0 === t0) pressEnd(clock);
      if (clock.hidden || hiddenNow()) return;
      const now = performance.now() - t0;
      AO.pressBeacon({ control, page: typeof location !== "undefined" ? location.pathname : "", ok: !no,
        mark_ms: clock.t0 === t0 ? clock.mark : null, answer_ms: ran !== null ? ran : now, end_ms: ran !== null ? now : null });
    };
    if (clock.moving) return send();
    // a page that goes before the frame (a reload, a link the answer follows) sends the figure as it goes
    unsent.add(send);
    frame(() => { if (unsent.delete(send)) send(); });
  };
  const unsent = new Set();
  if (typeof window !== "undefined" && window.addEventListener) {
    window.addEventListener("pagehide", () => { [...unsent].forEach((f) => { unsent.delete(f); f(); }); });
  }
  AO.pressTimed = (clock) => AO.pressDrawn(clock);
  // the press was answered *running* (§4.4 *A press is an operation*, TD-3242): the frame that draws it so — the row
  // marked at the press, its verb under way — is its answer, what the budget counts; the operation's end is drawn
  // later, by `AO.pressDrawn`, and timed as `end_ms`. A page that goes before the end sends the answer alone.
  AO.pressRunning = (clock) => {
    if (!clock || !clock.control || clock.drawn || clock.running !== null) return;
    const t0 = clock.t0;
    frame(() => {
      if (clock.t0 !== t0 || clock.drawn || clock.running !== null) return;
      clock.running = performance.now() - t0;
      const { control, refused: no } = clock;
      clock.gone = () => {
        if (clock.hidden || hiddenNow()) return;
        AO.pressBeacon({ control, page: typeof location !== "undefined" ? location.pathname : "", ok: !no,
          mark_ms: clock.mark, answer_ms: clock.running, end_ms: null });
      };
      unsent.add(clock.gone);
    });
  };
  // a press outside the click handler (§4.5 *Responsiveness*): `run(clock)` sends through `clock.fetch` or
  // `clock.sent(() => <a request>)` — the first send starts the clock, after any ask — and its answer is drawn when it returns;
  // a request answered with an error, or one that throws, is a refused press. `clock.moving` before a page move.
  AO.timePress = async (control, run) => {
    const clock = AO.pressClock();
    clock.sent = (send) => {  // `send` a function that sends: the clock starts before it runs
      AO.pressSent(clock, control);
      let p; try { p = Promise.resolve(send()); } catch (e) { p = Promise.reject(e); }  // sent now, in the press
      return p.then((r) => { if (r && r.ok === false) clock.refused = true; return r; },
        (e) => { clock.refused = true; throw e; });
    };
    clock.fetch = (url, init) => clock.sent(() => fetch(url, init));
    try { return await run(clock); }
    catch (e) { clock.refused = true; throw e; }
    finally { AO.pressDrawn(clock); }
  };

  // ---- After an answer (§4.5 screen 12, §4.5a *Undo*, *Try again / Change answer*; TD-3496) ----------------------
  // On the Queue and a card's page a pressed answer is held `person.answer_undo` seconds (`body[data-undo]`) before
  // it is sent, the page's own record of it (`AO.answers`, by its item) drawn again by whatever redraws the item.
  // It is sent at the end of the wait, or at once when the page is left or hidden; from then on the same record
  // carries it: *Being written*, *You answered*, or *Not sent* with **Try again**. What was sent and has not been
  // heard to land is kept in the browser's storage (`ao.unsent`), so a later load asks the home after it.
  AO.answers = {};  // item key → record
  AO.UNSENT_AGE = 86400000;  // a day, as long as the home knows an id
  AO.LOST_AFTER = 10000;  // an id the home does not know is *Sending* this long from its sending, then *Not sent*
  const ANSWER_SAID = "A session picks this up next.";
  // a held answer's line, which holds its card as an open words box does (§4.5 *While held nothing has been sent*)
  AO.qHeld = ".qhold[data-state^='held:']";
  AO.qBoxed = `.qsay, ${AO.qHeld}`;
  const holdSaid = (name) => {
    if (typeof CustomEvent === "undefined" || !document.dispatchEvent) return;
    AO.sayHold();
    document.dispatchEvent(new CustomEvent(name));
  };
  AO.answerWait = () => {
    const n = Number(document.body && document.body.dataset ? document.body.dataset.undo : NaN);
    return Number.isFinite(n) && n >= 0 ? n : 5;
  };
  AO.onAnswerPage = () => typeof location !== "undefined" && /^\/(queue|card\/)/.test(location.pathname || "");
  const answerStore = {
    read() { try { return JSON.parse(localStorage.getItem("ao.unsent") || "{}") || {}; } catch (e) { return {}; } },
    write(v) { try { localStorage.setItem("ao.unsent", JSON.stringify(v)); } catch (e) { /* kept by its page alone */ } },
    put(rec) {
      const v = this.read();
      v[rec.id] = { id: rec.id, key: rec.key, act: rec.act, url: rec.url, body: rec.body, words: rec.words, said: rec.said,
        box: rec.box, sig: rec.sig, at: rec.at, why: rec.why || "", noretry: !!rec.noretry };
      this.write(v);
    },
    drop(id) { const v = this.read(); if (v[id]) { delete v[id]; this.write(v); } },
  };
  // a press the page holds: an answer, typed words, Done, Not clear, Go with it, Lift the hold or Go now, on the
  // Queue or a card's page
  AO.holdKind = function (b) {
    const a = b.dataset.act;
    if (a === "not-clear" || a === "answer" || a === "reply" || a === "gowithit" || a === "ledger" || a === "ledger_reply"
      || a === "board_reply" || a === "board_notright") return a;
    if (a === "board" && (b.dataset.boardAct === "done" || b.dataset.boardAct === "decide")) return a;
    return "";
  };
  const itemOf = (key) => (key.startsWith("q:") ? AO.qFind(key.slice(2))
    : document.querySelector(`.qcard .mailrow[data-msg="${CSS.escape(key)}"]`));
  // the controls that answer an item: none of them once it is answered
  const answerable = (row) => !!row.querySelector(".qanswers [data-act]:not([data-act=ledger_start]), .sugg [data-act]");
  // a steer whose bound would pass inside the wait is sent on the press
  const boundNear = (row, wait) => {
    const t = row && row.querySelector(".timeleft[data-deadline]");
    const at = t ? Date.parse(t.dataset.deadline) : NaN;
    return Number.isFinite(at) && at - Date.now() <= wait * 1000;
  };

  // the press, read off its control as it is pressed: what is sent, by which route, and what the lines say
  AO.answerPress = async function (b) {
    const d = { ...b.dataset }, a = d.act, line = lineText(b), row = b.closest(".mailrow");
    const label = String((b.querySelector(".alabel") || b).textContent || "").replace(/^✓\s*/, "").trim();
    const compose = async (opts) => AO.compose({ reply: true, item: AO.answerItem(b), row: AO.answerRow(b), ...opts,
      text: AO.takeBack(b) || opts.text || "" });
    const unclear = a === "not-clear" ? d.via || "mail" : "";
    const lineNo = () => (d.line === undefined ? null : Number(d.line));
    let url = "", body = {}, words = label;
    if (unclear === "mail" || a === "gowithit") {
      url = `/api/person/${a === "gowithit" ? "gowithit" : "notclear"}`; body = { msg: d.msg };
    } else if (unclear === "board" || a === "board") {
      url = "/api/person/board";
      body = { action: d.boardAct, board: d.board, line: Number(d.line), text: line, key: d.key || "" };
      if (body.action === "decide") { body.answer = d.answer; body.answers = JSON.parse(d.answers || "[]"); }
      if (unclear) { body.not_clear = true; body.kind = d.kind || "decide"; }
      if (body.action === "done") words = "Done";
    } else if (a === "answer") {
      url = "/api/person/reply"; body = { reply_to: d.msg, answer: Number(d.index) };
      if (d.lift) body.builds = liftBuilds(d);
    } else if (a === "reply") {
      url = "/api/person/reply";
      if (d.says) body = { reply_to: d.msg, text: d.says };
      else {
        const m = await compose({ to: d.name, quote: d.quote, line: d.line || "", id: d.from || "",
          when: { ask: d.whenAsk || "", note: d.whenNote || "" }, text: d.begun || "" });
        if (!m) return null;
        body = { reply_to: d.msg, text: m.text };
        if (d.form) { AO.formFilled(m.text, d.begun); body.form = Number(d.form); }
        words = m.text;
      }
    } else if (a === "board_reply") {
      const m = await compose({ to: d.name || "the board", quote: line, keep: d.key || "", foot: d.foot || "" });
      if (!m) return null;
      let refs = [];
      try { refs = JSON.parse(d.refs || "[]"); } catch (_) { refs = []; }
      url = "/api/person/board";
      body = { action: "reply", board: d.board, line: lineNo(), text: line, key: d.key || "", reply: m.text, refs };
      if (d.pair) body.hand = { repo: d.repo, head: d.head };
      words = m.text;
    } else if (a === "board_notright") {
      const begun = d.begun || "Not right: ";
      const m = await compose({ to: d.name || "the board", quote: line, text: begun, keep: d.key || "" });
      if (!m) return null;
      words = m.text.split(/\s+/).filter(Boolean).join(" ");
      AO.formFilled(words, begun);
      url = "/api/person/board";
      body = { action: "decide", board: d.board, line: lineNo(), text: line, key: d.key || "", answer: words,
        answers: JSON.parse(d.answers || "[]"), form: Number(d.form || 1) };
      if (d.pair) body.hand = { repo: d.repo, head: d.head };
    } else {
      url = "/api/person/ledger"; body = { repo: d.repo, id: d.ref };
      if (d.road) {
        const m = await compose({ to: d.name || "the board", quote: d.quote, empty: true });
        if (!m) return null;
        body.road = d.road; body.words = m.text;
        words = `${d.road === "done" ? "Done" : "Back to design"}: ${m.text}`;
      } else if (a === "ledger_reply") {
        const m = await compose({ to: d.name || "the board", quote: d.quote, text: d.begun || "" });
        if (!m) return null;
        body.words = m.text; words = m.text;
        if (d.form) { AO.formFilled(m.text, d.begun); body.form = Number(d.form); }
      } else if (d.lift) {
        body.builds = liftBuilds(d);
        if (d.liftReply) body.lift_reply = d.liftReply; else body.lift = true;
        // what the confirm said, every entry the press lifts, the press line says
        words = `${label.split(" — ")[0]}, lifts ${[d.ref, ...body.builds].join(", ")}`;
      } else if (unclear) body.not_clear = true;
      else if (d.words) body.words = d.words;
      else if (d.go) body.go = true;
      else body.answer = Number(d.index);
      if (body.words === "done" && !body.road) words = "Done";
    }
    if (a === "gowithit") words = "Go with it";
    if (unclear) words = "Not clear";
    return { url, body, words };
  };
  // the item a control answers: a mail row's key, else a tree row's or card header's
  const keyOf = (b) => {
    const row = b.closest(".mailrow");
    if (row) return row.dataset.msg;
    const t = b.closest(".qrow[data-qid]") || b.closest(".qhead[data-qid]");
    return t ? `q:${AO.qKey(t)}` : "";
  };
  // the box a control opens to be typed in, null for one that sends on the press: an item can offer several of one
  // `act` (a form beside **Answer…**, two forms, a road beside **Lift the hold**)
  const boxOf = (d) => {
    const a = d.act;
    const opens = (a === "reply" && !d.says) || a === "board_reply" || a === "board_notright" || a === "ledger_reply"
      || (a === "ledger" && !!d.road);
    return opens ? { act: a, form: d.form || "", road: d.road || "", ref: d.ref || "" } : null;
  };
  const sameBox = (x, y) => !!x && !!y && x.act === y.act && x.form === y.form && x.road === y.road && x.ref === y.ref;
  // the words put back in the box by **Undo** and **Change answer**, for the box that wrote them
  AO.takeBack = (b) => {
    const put = AO.put;
    if (!put || put.key !== keyOf(b) || !sameBox(put.box, boxOf(b.dataset))) return "";
    AO.put = null;
    return put.words;
  };

  // whether `b`'s press is one of these: claimed here, and carried from here on
  AO.heldPress = function (b) {
    AO.answersListen();
    if (!AO.onAnswerPage() || !AO.holdKind(b) || !b.closest(".qcard") || b.closest(".staterow")) return false;
    const row = b.closest(".mailrow"), key = keyOf(b);
    if (!key) return false;
    const had = AO.answers[key];
    if (had && had.state !== "failed") {  // an item has no second answer while it has one: its ⋯ says so
      AO.toast(`Not sent: an answer here is already on its way — ${had.words}`);
      return true;
    }
    const menu = b.closest("details.more"); if (menu) menu.open = false;
    AO.answerPress(b).then((got) => {
      if (!got) return;
      const at = row && row.isConnected ? row : itemOf(key);
      const rec = { ...got, key, act: b.dataset.act, box: boxOf(b.dataset), id: AO.mintKey(), sig: (at && at.dataset.sig) || "",
        said: b.dataset.said || ANSWER_SAID, control: AO.pressKey(b.dataset.act, b.dataset.boardAct) };
      rec.body = { ...rec.body, op: rec.id, wait: AO.OP_WAIT, was: rec.sig };
      if (had) answerStore.drop(had.id);  // a new answer in place of one that was not sent is a new press
      AO.answers[key] = rec;
      const wait = AO.answerWait();
      if (!wait || boundNear(at, wait)) { AO.sendAnswer(rec); return; }
      rec.state = "held"; rec.until = Date.now() + wait * 1000; rec.width = String(wait).length + 1;
      const had2 = at && at.contains(document.activeElement);
      AO.drawAnswer(rec);
      if (had2 || document.activeElement === document.body) AO.answerFocus(rec, "[data-answer-undo]");
      holdSaid("ao:holdbegin");
      tickSoon();
    }, (e) => AO.toast(e.message));
    return true;
  };

  let tick = null;
  // the whole seconds left, rounded up, read from the time the hold ends and never counted in ticks
  AO.secondsLeft = (rec, now = Date.now()) => Math.max(1, Math.ceil((rec.until - now) / 1000));
  const tickSoon = () => {
    if (tick) return;
    const held = Object.values(AO.answers).filter((r) => r.state === "held");
    if (!held.length) return;
    const now = Date.now();
    // the next moment a number changes, or a hold ends
    const next = Math.min(...held.map((r) => Math.max(0, r.until - now) % 1000 || 1000));
    tick = setTimeout(() => {
      tick = null;
      Object.values(AO.answers).forEach((r) => {
        if (r.state !== "held") return;
        if (Date.now() >= r.until) { AO.sendAnswer(r); return; }
        const el = itemOf(r.key);
        const n = el && el.parentElement && el.querySelector(".qhn");
        if (n) n.textContent = `${AO.secondsLeft(r)}s`;
      });
      tickSoon();
    }, Math.max(20, next));
  };

  const node = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const button = (cls, mark, text) => {
    const b = node("button", cls, text);
    b.type = "button"; b.dataset[mark] = "";
    return b;
  };
  // the item's line, built from the record: what a redraw puts back
  AO.answerLine = function (rec) {
    const bad = rec.state === "failed";
    const line = node("div", `qpress qhold ${bad ? "qp-stalled" : "qp-idle"}`);
    line.dataset.state = `${rec.state}:${rec.why || ""}:${rec.changed ? 1 : 0}`;
    line.setAttribute("role", "status");
    const strong = node("strong", "", rec.words);
    if (rec.state === "held") {
      const count = node("span", "qhcount", "Sending in ");
      count.setAttribute("aria-hidden", "true");  // else a screen reader reads every second
      const n = node("b", "qhn", `${AO.secondsLeft(rec)}s`);
      n.style.minWidth = `${rec.width}ch`;
      count.append(n, ": ");
      line.append(count, node("span", "qhsr", "Sending: "), strong, " ", button("btn sm qundo", "answerUndo", "Undo"));
    } else if (rec.state === "asking") line.append("Sending: ", strong);
    else if (rec.state === "writing") line.append("You answered: ", strong, ". Being written.");
    else if (rec.state === "sent") line.append("You answered: ", strong, `. ${rec.said}`);
    else {
      const why = rec.why.charAt(0).toUpperCase() + rec.why.slice(1);
      line.append("Not sent: ", strong, `. ${why}${/[.?!]$/.test(rec.why) ? "" : "."}`);
      if (!rec.changed) {
        line.append(" ");
        if (!rec.noretry) line.append(button("btn sm primary", "answerRetry", "Try again"), " ");
        line.append(button("btn sm ghost", "answerChange", "Change answer"));
      }
    }
    line.dataset.key = rec.key;
    return line;
  };
  // the item as the record says it is, drawn once: a redraw that took the line draws it again
  AO.drawAnswer = function (rec) {
    const el = itemOf(rec.key);
    if (!el) return;
    const want = `${rec.state}:${rec.why || ""}:${rec.changed ? 1 : 0}`;
    const had = el.querySelector(".qhold");
    if (rec.state === "held" || rec.state === "asking" || (rec.state === "failed" && !rec.changed)) {
      el.classList.add("qholding"); el.classList.remove("qsent");
    } else if (rec.state === "writing" || rec.state === "sent") {
      el.classList.add("qsent"); el.classList.remove("qholding");
    } else el.classList.remove("qholding", "qsent");
    if (had && had.dataset.state === want) return;
    if (had) had.remove();
    const line = AO.answerLine(rec);
    const at = el.querySelector(".qpress.qp-err") || el.querySelector(".qabar, .qanswers, .sugg");
    if (at) at.before(line); else el.append(line);
  };
  const unDrawAnswer = (rec) => {
    const el = itemOf(rec.key);
    if (!el) return;
    el.querySelectorAll(".qhold").forEach((x) => x.remove());
    el.classList.remove("qholding", "qsent");
  };
  AO.answerFocus = (rec, sel) => {
    const el = itemOf(rec.key), x = el && el.querySelector(sel);
    if (x) x.focus({ preventScroll: true });
  };
  const firstAnswer = ".qanswers [data-act]:not([data-act=ledger_start]), .sugg [data-act]";
  const forget = (rec) => {
    unDrawAnswer(rec); answerStore.drop(rec.id); if (AO.answers[rec.key] === rec) delete AO.answers[rec.key];
    if (rec.state === "held") holdSaid("ao:holdend");
  };
  // an item answered or closed by another road inside the wait: the held answer dropped, and said
  const dropAnswered = (rec) => { forget(rec); AO.toast(`Not sent: ${rec.words}. It was already answered.`); };
  // a reading's copy `root`, before it is drawn: a held card's values wait, so what the reading says of a held item is
  // read here. `whole`: the reading holds every item of the page, so one it lacks is gone (a card's page; on the Queue a
  // card can be a stub, and its *gone* is drawn under the hold)
  AO.answersRead = function (root, whole) {
    Object.values(AO.answers).forEach((rec) => {
      if (rec.state !== "held" || rec.key.startsWith("q:")) return;
      const r = root.querySelector(`.qcard .mailrow[data-msg="${CSS.escape(rec.key)}"]`);
      if (r ? !answerable(r) : whole) dropAnswered(rec);
    });
  };
  // **Undo**, and **Change answer**: the buttons back, or the box with the words typed. It presses nothing that
  // sends: only the control that opened the box the words were typed in.
  AO.answerBack = function (rec) {
    const el = itemOf(rec.key);
    const had = el && el.contains(document.activeElement);
    forget(rec);
    if (!el) return;
    if (rec.box) {
      el.querySelectorAll("details.qdots").forEach((d) => AO.fillMenu(d));  // a ⋯'s items are drawn when asked for
      const x = [...el.querySelectorAll(`[data-act="${rec.box.act}"]`)].find((c) => sameBox(boxOf(c.dataset), rec.box));
      if (x) {
        const words = [rec.body.reply, rec.body.words, rec.body.text, rec.body.answer].find((w) => typeof w === "string");
        AO.put = { key: rec.key, box: rec.box, words: words || "" };
        x.click();
        return;
      }
    }
    if (had) AO.answerFocus(rec, firstAnswer);
  };

  // sent: the page's record written first, so a page that goes now leaves it behind; `leaving` sends by a request
  // the browser finishes without the page
  AO.sendAnswer = async function (rec, leaving) {
    const el = itemOf(rec.key);
    const had = el && el.contains(document.activeElement);
    const wasHeld = rec.state === "held";
    rec.state = "writing"; rec.why = ""; rec.changed = false; rec.at = Date.now();
    answerStore.put(rec);
    AO.opMineAdd(rec.id);
    if (el) {
      AO.clearPressErr(el); delete AO.pressErrs[rec.key];
      if (!rec.key.startsWith("q:")) {
        AO.inflight[rec.key] = { leaves: false, verb: "", kind: "said", until: Date.now() + 60000 };
        AO.qcardOff(el, rec.key);  // the counts and the block follow the press from the send
      }
    }
    AO.drawAnswer(rec);
    if (had) AO.answerFocus(rec, ".qistart");
    if (wasHeld) holdSaid("ao:holdend");
    try {
      await AO.timePress(rec.control, async (clock) => {
        const r = await clock.fetch(rec.url, { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify(rec.body), keepalive: !!leaving });
        AO.pressKeep(r.headers && r.headers.get ? r.headers.get("X-Rows-Press") : null);
        if (!r.ok) {
          let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {}
          const err = new Error(t); err.status = r.status;
          err.sent = !!(r.headers && r.headers.get && r.headers.get("X-AO-Sent")); throw err;
        }
        let res = await r.json();
        if (res && res.state === "running" && res.op) res = await AO.opWait(res.op, res.started, rec.key);
        AO.answerLanded(rec, res || {});
      });
    } catch (e) { AO.answerFailed(rec, e); }
  };
  AO.answerLanded = function (rec, res) {
    answerStore.drop(rec.id);
    rec.state = "sent";
    if (res.failed) {  // a lift written whose reply failed: no refusal, and nothing claimed unsent
      rec.state = "failed"; rec.why = `the hold is lifted; telling its asker failed: ${res.failed}`;
      rec.noretry = true;
    }
    const el = itemOf(rec.key);
    if (rec.state === "sent" && rec.body.action === "done" && el && el.closest(".qstep")) {
      // a grouped step's line closed leaves the box, as **All done** takes it (TD-3497)
      AO.inflight[rec.key] = { leaves: true, verb: AO.pressVerb("board_done"), kind: "left", until: Date.now() + 60000 };
      delete AO.answers[rec.key];
      el.remove();
      AO.qStepsDraw();
    } else AO.drawAnswer(rec);
    if (res.handed) AO.toast(res.handed.words, res.handed.ok);
    else if (res.note) AO.toast(res.note, true);
    else if (res.lifted && typeof res.lifted === "string") AO.toast(`hold lifted on ${res.lifted.split("#").pop()}`, true);
    if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
  };
  // **Not sent**: the home refused it, it failed while it was written, or it never arrived
  AO.answerFailed = function (rec, e) {
    // a 503 that wrote nothing is the host agent being down: the home said nothing
    const answered = !!e && !!e.status && !(e.status === 503 && !e.sent);
    rec.state = "failed";
    rec.why = answered ? String(e.message || "it failed") : "shiftlead did not respond";
    // one that had written something says what, and is not sent again; no answer at all, the home down among them,
    // is safe under its id
    rec.noretry = !!(e && e.sent);
    answerStore.put(rec);
    if (!rec.key.startsWith("q:")) { delete AO.inflight[rec.key]; AO.qcardBack(rec.key); }
    AO.drawAnswer(rec);
    if (!itemOf(rec.key)) AO.toast(`Not sent: ${rec.words}. ${rec.why}`);
    if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
  };

  // whatever redraws the items: the lines put back, a held answer whose item another road answered dropped
  AO.answersRedraw = function () {
    Object.values(AO.answers).forEach((rec) => {
      if (rec.key.startsWith("q:")) { AO.drawAnswer(rec); return; }
      const el = itemOf(rec.key);
      // an item the re-read holds as gone was answered elsewhere under the person
      const gone = !!el && el.classList.contains("qgone");
      const open = !!el && answerable(el);
      if (open && !gone) rec.stood = rec.state;
      if (rec.state === "held") {
        // one not on the page at all is not known to be answered: it is sent at its time, and the home says
        if (el && (!open || gone)) { dropAnswered(rec); return; }
      } else if (rec.state === "failed") {
        // the item no longer asks: the line goes — once it has been seen asking since the failure, since the row
        // may still read the person's own press until the failure is read back
        if (!open && rec.stood === "failed") { if (el) forget(rec); return; }
        if (!open) { AO.drawAnswer(rec); return; }
        rec.changed = !!rec.sig && !!el.dataset.sig && el.dataset.sig !== rec.sig;  // the new question's own buttons
      } else if (el && el.querySelector(".qpress:not(.qhold):not(.qp-err)")) {
        // the reading says it now, in the same words; one still being written is kept, since it may yet fail
        if (rec.state === "sent") forget(rec); else unDrawAnswer(rec);
        return;
      }
      AO.drawAnswer(rec);
    });
  };

  // a *Not sent* line ends at its item's next operation, by whoever's press, as a refused line does (TD-3199)
  AO.answersEnds = function (op, targets) {
    Object.values(AO.answers).forEach((rec) => {
      if (rec.state === "failed" && rec.id !== op.id
        && targets.some((t) => rec.key === t || rec.key.endsWith(`:${t}`))) forget(rec);
    });
  };

  // a load: what was sent and has not been heard to land
  AO.answersResume = async function () {
    if (!AO.onAnswerPage()) return;
    const kept = answerStore.read();
    for (const k of Object.keys(kept)) {
      const r = kept[k];
      if (Date.now() - r.at > AO.UNSENT_AGE) { answerStore.drop(k); continue; }
      const el = itemOf(r.key);
      if (!el) continue;
      if (!r.key.startsWith("q:") && !answerable(el)) { answerStore.drop(k); continue; }
      const rec = { ...r, act: r.act || "", control: "answer" };
      AO.answers[rec.key] = rec;
      if (rec.why) { rec.state = "failed"; rec.changed = !!rec.sig && !!el.dataset.sig && el.dataset.sig !== rec.sig; AO.drawAnswer(rec); continue; }
      rec.state = "asking";
      AO.answerAsk(rec);
    }
  };
  AO.answerAsk = async function (rec) {
    let got = null;
    try { got = await AO.opsAsk([rec.id]); } catch (e) { /* asked again below */ }
    if (AO.answers[rec.key] !== rec) return;
    const o = got && (got.ops || []).find((x) => x.id === rec.id);
    if (o && o.state === "done") { forget(rec); if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage(); return; }
    if (o && o.state === "failed") {
      rec.state = "failed"; rec.why = o.error || "it failed";
      // one a restart cut off: the home's words and **Change answer** alone
      rec.noretry = !!o.sent;
      answerStore.put(rec); AO.drawAnswer(rec); return;
    }
    rec.state = o ? "writing" : "asking";
    if (!o && Date.now() - rec.at >= AO.LOST_AFTER) {
      rec.state = "failed"; rec.why = "it did not reach shiftlead"; answerStore.put(rec); AO.drawAnswer(rec); return;
    }
    AO.drawAnswer(rec);
    setTimeout(() => AO.answerAsk(rec), 1000);
  };

  // the hold lasts while the page is in front of the person
  AO.answersFlush = function () {
    Object.values(AO.answers).forEach((r) => { if (r.state === "held") AO.sendAnswer(r, true); });
  };
  // heard from the first answer held: a page with none held has nothing to send as it goes
  let listening = false;
  AO.answersListen = function () {
    if (listening || typeof window === "undefined" || !window.addEventListener) return;
    listening = true;
    window.addEventListener("pagehide", () => AO.answersFlush());
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") AO.answersFlush(); });
  };
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("click", (ev) => {
      const x = ev.target && ev.target.closest && ev.target.closest("[data-answer-undo], [data-answer-retry], [data-answer-change]");
      if (!x) return;
      const line = x.closest(".qhold"), rec = line && AO.answers[line.dataset.key];
      if (!rec) return;
      if (x.hasAttribute("data-answer-retry")) AO.sendAnswer(rec);  // the same press, under its own id
      else AO.answerBack(rec);
    });
    const start = () => {
      if (!AO.onAnswerPage() || typeof MutationObserver === "undefined") return;
      let due = false;
      new MutationObserver(() => {
        if (due || !Object.keys(AO.answers).length) return;
        due = true;
        queueMicrotask(() => { due = false; AO.answersRedraw(); });
      }).observe(document.body, { childList: true, subtree: true });
      AO.answersResume();
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
    else start();
  }

  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-act], [data-copy]");
    if (!b) return;
    const clock = AO.pressClock();
    // a control whose press is in flight, or one the template draws marked, sends nothing and asks nothing (TD-1997)
    if (AO.pressMarked(b)) { ev.preventDefault(); return; }
    // on the Queue and a card's page an answer is held before it is sent (§4.5 screen 12 *After an answer*, TD-3496)
    if (b.dataset.act && AO.heldPress(b)) { ev.preventDefault(); return; }
    // a write that rejects or throws (no clipboard outside a secure context) is refused aloud, as copyWith's (TD-1292)
    if (b.dataset.copy) {
      Promise.resolve().then(() => navigator.clipboard.writeText(b.dataset.copy)).then(
        () => AO.toast(b.dataset.copied || "copied", true), () => AO.toast("clipboard blocked (needs https or localhost)", false));
      return;
    }
    // **Not clear** (§4.10 rule 6, TD-1853): one control, its road the item's — mail's `notclear`, a board line's
    // decide, a ledger entry's decide — each sent marked `not_clear`, the server writing the fixed words
    const notClear = b.dataset.act === "not-clear" ? b.dataset.via || "mail" : "";
    const id = b.dataset.id;
    const action = notClear === "board" ? "board" : notClear === "ledger" ? "ledger" : notClear ? "notclear" : b.dataset.act;
    // §4.5 screen 12 *Three verbs: Answer* (TD-1555): what an Answer… sends is read from the button **when it is
    // pressed** — a copy of its data and its line, never the button again after the box closes
    const at = { ...b.dataset }, atLine = lineText(b), atItem = AO.answerItem(b);
    // the Queue card the press was on, read now: a refusal ends any hold on it (§4.5 screen 12, TD-1761)
    const atCard = (b.closest(".qcard[data-card]") || { dataset: {} }).dataset.card || "";
    // the Queue's promote line the press was on (TD-2406), by its key: a re-read may have replaced the node
    const atPromote = (b.closest(".qpromote[data-qid]") || { dataset: {} }).dataset.qid || "";
    // the control's own label, read now: a refusal names it by it (TD-1997), never by its wire name
    const atLabel = String(b.textContent || "").trim();
    let markKey = "", moving = false;  // a no-row press's in-flight key; a press whose answer moves the page
    let refusedOn = false;
    let action2 = null;  // the endpoint's name when it differs from the button's (controllers chip)
    // design §4.5a **Inbox row: state** (TD-069 step 2): a state row on the Inbox page carries the
    // card's own controls, so the press goes to the card's own route — and the row, which is the
    // state and not a copy of it, leaves the moment the state is answered.
    // a board row (TD-069 step 3) goes the way a state row does: out on the answer, back on a refusal
    const staterow = b.closest(".staterow, .boardrow");
    // §4.5 screen 6 *A control answers the press* (TD-340): in the frame before the request leaves, the
    // row is marked pending, and a row the press takes away leaves with a toast that waits for the
    // answer; a press that asks first (a prompt, a composer) is marked once it is answered
    const row = b.closest(".mailrow");
    const key = AO.pressKey(action, b.dataset.boardAct);
    // §4.5 screen 6 rule 4 (TD-1321): a ledger entry's decide leaves with its row (Done… and Back to design… too,
    // where they are its row's inline controls); a board line's decide and Reply stay, drawn (`drawn`)
    // Have a session do it's hand-off (TD-1660) stays pending in place until the route's one answer
    const keeps = ["suspend", "board_decide", "board_hand", "board_reply", "board_notright", "board_add"].includes(key);
    const ledgerish = action === "ledger" || action === "ledger_reply";
    const leaves = !!row && !keeps && (PRESS_LEAVES.includes(key) || !!staterow || ledgerish);
    const drawn = !!row && ["board_decide", "board_notright", "board_reply"].includes(key);
    // rule 4's words, from the road where there is one: what the waiting toast says, and what a refusal was not
    const road = b.dataset.road;
    // **Lift the hold** (§4.4 *Lift the hold is a lift on the press*, TD-1829): the gate lifted on the press, no line
    const lifting = ledgerish && !!b.dataset.lift;
    const r4 = road === "done" ? ["done", "not done"] : road === "design" ? ["back to design", "not sent back to design"]
      : lifting ? ["lifting the hold", "hold not lifted"]
      : key === "board_reply" ? ["replying", "not replied"] : ledgerish || drawn ? ["deciding", "not decided"] : null;
    const msgOf = row && row.dataset.msg;
    // a Queue card's ⋯ (TD-1321 slice 2): no row, so the press finds its target — a row's, else the header's
    const qt = !row && (road || lifting) ? b.closest(".qrow[data-qid]") || b.closest(".qhead[data-qid]") : null;
    const qkey = qt ? AO.qKey(qt) : "", qled = qt ? `ledger:${b.dataset.repo}:${b.dataset.ref}` : "";
    let waiting = null, left = false;
    // the item as drawn at the press, so a refusal can tell when a re-read draws it otherwise (TD-1843)
    const atRow = row || (qled ? document.querySelector(`.mailrow[data-msg="${CSS.escape(qled)}"]`) : null);
    const atSig = AO.itemSig(atRow);
    // a board's or a ledger's press is an operation (§4.4, TD-3193): it carries the row's signature as the rows
    // build made it (`data-sig`), never one of the page's making, and its entry id for a load to find it by
    const opPress = { was: (atRow && atRow.dataset.sig) || "", msg: msgOf || qled || "", clock,
      orphan: !!(atRow && atRow.hasAttribute && atRow.hasAttribute("data-orphaned")) };
    const say = (text, ok, href) => {
      if (!waiting) return AO.toast(text, ok, href);
      const w = waiting; waiting = null;
      return w.settle(text, ok, href);
    };
    // the row as the page draws it now: a re-read while the request was out has replaced the captured node
    const fresh = () => (row && row.isConnected ? row : msgOf ? document.querySelector(`.mailrow[data-msg="${CSS.escape(msgOf)}"]`) : null);
    const pressed = (text) => {
      AO.pressSent(clock, key);
      // a press with no row (§4.5 screen 6 rule 2, TD-1997): the control itself, in the press's frame; a Queue card's
      // ⋯ press keeps `qpressed`'s drawing
      if (!row && !qt) {
        markKey = AO.pressBegin(b, key);
        return;
      }
      if (!row || !row.isConnected) return;
      // a Queue card's own state follows the press (TD-1461): taken before the row leaves; a board Reply takes nothing
      if (r4 && key !== "board_reply") AO.qcardOff(row, msgOf);
      delete AO.pressErrs[row.dataset.msg];
      AO.clearPressErr(row);
      const verb = b.dataset.verb || AO.pressVerb(key);
      if (drawn) {
        // drawn in the press's frame, the row kept and not dimmed (rule 4)
        const reply = key === "board_reply";
        const f = { leaves: false, verb, kind: reply ? "reply" : "decided", out: true, text: "" };
        if (reply) { f.replies = row.querySelectorAll(".st.boardreply").length; f.text = `${text} — landing on the board…`; AO.drawReply(row, f.text); }
        else { f.text = `decided: ${text} — landing on the board…`; AO.drawDecided(row, f.text); }
        AO.drawOff(row);
        if (row.dataset.msg) AO.inflight[row.dataset.msg] = f;
        if (!row.contains(document.activeElement) || document.activeElement.disabled) row.focus({ preventScroll: true });
        waiting = AO.toast(`${r4[0]} — landing on the board…`, true, null, true);
        return;
      }
      AO.markPending(row, verb);
      // an answered rule 4 press's minute is not overwritten by a later press of another kind on the row
      const kept = AO.inflight[row.dataset.msg];
      if (row.dataset.msg && !(kept && kept.until && !r4)) AO.inflight[row.dataset.msg] = leaves && r4 ? { leaves, verb, kind: "left" } : { leaves, verb };
      if (!leaves) return;
      // the control goes with its row, and while it holds the focus the refresh would decline to redraw
      if (row.contains(document.activeElement)) document.activeElement.blur();
      AO.handRing(row); AO.qPressDrawn(row); row.remove(); left = true;
      const what = verb.replace(/…$/, "");
      waiting = AO.toast(lifting ? "lifting the hold…" : r4 ? `${r4[0]} — writing on the board…` : action === "board" ? `${what} — landing on the board…` : `${what}…`, true, null, true);
    };
    // the ⋯'s press: the target's state cell and its ⋯ off; the card's *ledger · your decision* row for the entry leaves
    const qpressed = () => {
      AO.pressSent(clock, key);
      const text = lifting ? "lifting the hold…" : `${r4[0]} — writing on the board…`;
      AO.drawQState(qt, text, true);
      AO.inflight[qkey] = { kind: "qrow", text };
      delete AO.pressErrs[qled];
      $$(`.mailrow[data-msg="${CSS.escape(qled)}"]`).forEach((r) => { AO.qcardOff(r, qled); AO.handRing(r); AO.qPressDrawn(r); r.remove(); });
      AO.inflight[qled] = { leaves: true, verb: AO.pressVerb(key), kind: "left" };
      waiting = AO.toast(text, true, null, true);
    };
    const qanswered = () => {
      const t = AO.qFind(qkey);
      if (t) AO.drawQState(t, lifting ? "hold lifted" : `${r4[0]} — written on the board`, false);
      const f = AO.inflight[qled];
      if (f) f.until = Date.now() + 60000;
    };
    // the answer (rule 4): the kept entry gets the answered words, for a minute's re-reads, and the row as the page
    // draws it now is rewritten — never the captured node alone
    const answered = (text) => {
      const f = msgOf && AO.inflight[msgOf];
      if (!f) return;
      f.until = Date.now() + 60000; f.out = false;
      if (text !== undefined) f.text = text;
      const r = fresh();
      if (!r) return;
      // a re-read that already drew the result from the board is left as the board says: never a second line
      if ((f.kind === "decided" || f.kind === "reply") && !AO.redraw(r, f)) delete AO.inflight[msgOf];
      if (f.kind !== "left") AO.drawOn(r);
    };
    // on the Queue and a card's page **Dismiss** asks nothing (§4.5 screen 12 *What asks to confirm*)
    if (b.dataset.confirm && !(action === "dismiss" && AO.onAnswerPage()) && !confirm(b.dataset.confirm)) return;
    if (action === "popout") { const m = b.closest("details.more"); if (m) m.open = false; AO.popOut(id); return; }
    // A choice made in a row's *more ▾* or *Snooze* menu folds that menu — and only a menu: the
    // nearest `<details>` of any kind used to be closed, and a control that sits in no menu (an FYI
    // row's Dismiss, a snoozed row's own press) has the *section* as its nearest one, so dismissing
    // an entry closed the FYI list under the person (Paul, 2026-09-20; TD-079).
    const menu = b.closest("details.more"); if (menu) menu.open = false;
    try {
      // §4.5a *Focus: Open shell here* (TD-577): the pressing page stays; the shell opens beside it
      if (action === "shell-here") {
        AO.pressSent(clock, key);  // timed as every press is (§4.5 *Responsiveness*, TD-3191): its answer the tab it opens
        await AO.shellHere(id, b.dataset.dir, ev.shiftKey || !!AO.poppedId); return;
      }
      let body = {};
      // The Focus header's toggle carries the mode it is drawn for (TD-096: it is re-drawn in place
      // from the pushed delta, and `.btn.on` is a style); a card's *more* entry carries `.on`.
      // its `via` names the control for the mode's stamp (§4.5 *A taken-over member*, TD-1439)
      if (action === "mode") body = { unattended: "unattended" in b.dataset ? b.dataset.unattended !== "1" : !b.classList.contains("on"), via: b.dataset.via || null };
      // design §4.5a: **Drop** on a claimed progress item, and the grants chip (§4.8, TD-028 step 4)
      if (action === "drop") body = { ref: b.dataset.ref };
      if (action === "wrapup") body = { key: AO.mintKey() };  // one per press: a repeat types it once (TD-806)
      // design §4.5a **Deny** (TD-117): the reason box beside this Deny, if one was filled
      if (action === "deny") { const w = b.parentElement && b.parentElement.querySelector("input.denywhy"); body = AO.denyBody(w && w.value); }
      // a line per open prompt answers its own entry (§4.2 *Every entry is answerable where it is drawn*, TD-950)
      if ((action === "allow" || action === "deny") && b.dataset.call) body.call = b.dataset.call;
      if (action === "grants") body = b.classList.contains("off") ? { add: [b.dataset.grant] } : { remove: [b.dataset.grant] };
      // design §4.5a Focus **controllers** chip (§4.8, TD-036): remove one by clicking it, add one
      // by id. The agent decides what is allowed; a refusal comes back as the toast below.
      if (action === "uncontrol") { action2 = "controllers"; body = { remove: [b.dataset.who] }; }
      // design §4.5a Focus header **stops** badge (§6, TD-026): the same shape — the person types
      // a time, the agent parses it and says no if it cannot. Empty clears it, deliberately: a
      // session that should run on is a decision, not a restart.
      // design §4.5a **starts** note / **Start now** (§6 *Start time*, TD-152): `now`, or the time
      // asked for when the note itself is pressed on Focus
      if (action === "start") {
        let at = b.dataset.at || "now";
        if (b.dataset.ask) {
          const when = prompt("Start this session at… (20:00, +2h, an ISO time, or now)", "now");
          if (!when) return;
          at = when.trim();
        }
        body = { at };
      }
      if (action === "stop") {
        // Filled from the record, not from the badge: the badge reads "stops Mon 06:00" once the
        // stop is not today and gains "· wrap-up sent" after the agent has asked, and both of
        // those come back as a time the agent refuses. The record's UTC instant, shown in the
        // person's own clock as a local ISO string, round-trips exactly.
        const iso = b.dataset.until;
        let now = "";
        if (iso) {
          const d = new Date(iso);
          if (!isNaN(d)) now = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
        }
        const when = prompt("Stop this session at… (06:00, +8h, an ISO time; empty to clear)", now);
        if (when === null) return;
        body = { until: when.trim() };
      }
      // design §4.5a **Message**, Focus Inbox **Reply** and delete (§4.10): mail, never a send
      // an answer drawn again as a plain reply (§4.5 screen 12 *A press is never left stranded*, TD-1843): its words
      // sent as they are, with no box
      if (action === "reply" && at.says) body = { reply_to: at.msg, text: at.says };
      else if (action === "message" || action === "reply") {
        const m = await AO.compose({
          to: at.name || id, reply: action === "reply", quote: at.quote, line: at.line || "",
          // the addressee's session for Attach (TD-531): a Message's own card, a Reply's sender — none on a seat
          id: action === "reply" ? at.from || "" : at.seat ? "" : id,
          when: { ask: at.whenAsk || "", note: at.whenNote || "" }, text: at.begun || "",
          ...(action === "reply" ? { item: atItem, row: AO.answerRow(b) } : {}),
        });
        if (!m) return;
        body = action === "reply" ? { reply_to: at.msg, text: m.text } : m;
        // §4.5a **<head>…** (TD-1699): a form's box sends its index; the home puts the head back where it was
        // retyped away, so the page matches nothing — the look's **Not right…** is this case
        if (action === "reply" && at.form) { AO.formFilled(m.text, at.begun); body.form = Number(at.form); }
      }
      // design §4.5a **Inbox row: suggested answers** (§4.10, TD-070): a press is an ordinary
      // reply — the same route, the same RPC, the same wake — and what it sends is **the index**,
      // never the label. The server looks the text up from the entry it holds, so a tampered DOM
      // cannot make the person "say" something else under a given index, and the RPC re-checks
      // that the two agree. No confirm: a reply is mail, and a wrong press is followed by another.
      if (action === "answer") { action2 = "reply"; body = { reply_to: b.dataset.msg, answer: Number(b.dataset.index) }; }
      // a lifting answer's **Go now** (§4.4 *Go now lifts the design and its builds*, TD-2027): the held builds the
      // row drew ride the reply, so a set that grew since is the home's 409, never lifted unseen
      if (action === "answer" && b.dataset.lift) body.builds = liftBuilds(b.dataset);
      if (action === "unmail") body = { msg: b.dataset.msg };
      // design §4.5a **Inbox row: identity alarm** (§4.8a): a record's list, or — with no id — the
      // host's own. A person's act; the agent refuses it to every session. The control is
      // **Dismiss** and the wire name is `identity_ack`: a wire name is not a control, so the
      // rename of 2026-09-20 did not touch it (§4.5a).
      if (action === "identity_ack") body = { id: b.dataset.who || "" };
      // §4.8a *An alarm's answers* (TD-077 a2): **Suspend** — a person's own act on a session, and
      // the one control on an alarm row that **leaves the row standing**: it stops the session, it
      // does not answer the alarm. The confirm is the page's own words (the global gate reads
      // `data-confirm` before this runs), and `why` is left to the agent, which composes it from
      // the alarm's own fields — a page that wrote its own reason would be writing the record.
      if (action === "suspend") body = { id: b.dataset.who || "" };
      // §4.8a *An alarm's answers* (TD-077 b): **Log TD** — an answer, so the row goes. The agent
      // picks the controller and writes the words; the page sends only whose alarms they are.
      if (action === "identity_log") body = { id: b.dataset.who || "" };
      // design §4.5a **Inbox row: promote** (TD-132 slice 3, TD-226 slice 3): **Promote** and a failure
      // or held row's **Dismiss**, the person's own, to `/api/person/<action>` with the repo alone
      if (action === "promote") body = { repo: b.dataset.repo };
      // **Promote `<sha7>`** (§6 *The newest green commit*, TD-2406): `green` and the commit the button shows
      if (action === "promote" && b.dataset.green) body = { repo: b.dataset.repo, green: true, sha: b.dataset.sha || "" };
      // design §4.5a **Inbox row: CI not starting** (TD-687): **Re-run**, the person's own, with the account alone
      if (action === "ci_rerun") body = { owner: b.dataset.owner };
      // design §4.5a **Inbox row: team start** (§6 rule 8, TD-227): **Dismiss** is `clear_work` with the
      // team alone; **Start** is the team card's Start — the same route, its refusal in its own words
      if (action === "clear_work") body = { team: b.dataset.team };
      // §4.5a **Inbox row: cadence check failed** / **merged without its read** (TD-258): **Dismiss**
      // is `clear_mark` on the member's record — the PR for the first, every standing crossing for the second
      if (action === "clear_mark") body = { sid: b.dataset.sid, kind: b.dataset.kind, pr: b.dataset.pr ? Number(b.dataset.pr) : null };
      // §4.5a **Inbox row: sessions killed** (TD-2820): **Dismiss** is `killed_dismiss` with the incident's key alone
      if (action === "killed_dismiss") body = { key: b.dataset.key };
      // §4.5a **Inbox row: a notice** (TD-3599): the repo and the notice's key; **Dismiss** the reason it read
      if (action === "notice_offer") body = { root: b.dataset.root, key: b.dataset.key };
      if (action === "notice_dismiss") body = { root: b.dataset.root, key: b.dataset.key, reason: b.dataset.reason };
      // §4.5a **Inbox row: another login's PR** (TD-3151): **Hand over** is `pr_hand` with the PR and the head drawn
      if (action === "pr_hand") body = { repo: b.dataset.repo, n: Number(b.dataset.n), head: b.dataset.head };
      // a team that runs on (§6 rule 8 *A member that finished while its team runs on*, TD-466): **Start**
      // is `work_start` with the team, which replays the named members alone; a bound's refusal is the row's words
      if (action === "work_start" && b.dataset.running) body = { team: b.dataset.team };
      else if (action === "work_start") {
        const team = b.dataset.team;
        pressed();
        const r = await fetch(`/api/teams/${encodeURIComponent(team)}/start`, { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
        let o = {}; try { o = await r.json(); } catch (e) {}
        if (!r.ok) throw new Error(o.detail || r.statusText);
        say(o.text || `${team}: ${(o.sessions || []).length} session${(o.sessions || []).length === 1 ? "" : "s"} started`, true);
        (o.notes || []).forEach((w) => say(`${team}: ${w}`));
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // design §4.5a **Inbox row** controls (§4.10, TD-069 step 1): the person's own acts on their
      // own inbox. Each posts to `/api/person/<action>`, which calls the RPC caller-less; the agent
      // is the one that decides what may be done, and its refusal comes back as a toast.
      if (["pause", "resume", "gowithit", "notclear"].includes(action)) body = { msg: b.dataset.msg };
      // §4.5a **Send to reviewer** (TD-292 slice 4b): the look and its sender's team — the server
      // reads that team's techlead seat from `org.yml`, and the host agent's refusal is the toast
      if (action === "hand_look") body = { msg: b.dataset.msg, team: b.dataset.team };
      // a snoozed row's *now* (§4.10 *Snooze*, TD-373): no `until` clears it, back in its section
      if (action === "snooze" && b.dataset.when === "now") body = { msg: b.dataset.msg };
      else if (action === "snooze") {
        const until = snoozeUntil(b.dataset.when);
        if (!until) return;
        body = { msg: b.dataset.msg, until };
      }
      // design §4.10 *The Inbox is a queue* (TD-079 step 2): **Dismiss** — the one way a `note`,
      // an outcome debt or a trail entry leaves. A list of ids, because *Dismiss all* sends the
      // ones on screen; one press sends a list of one, through the same route and the same RPC.
      // the director's digest's **Dismiss all** (§4.5a, TD-1936) sends its own id and every act it lists
      if (action === "dismiss") body = { msg: b.dataset.msgs ? b.dataset.msgs.split(" ").filter(Boolean) : [b.dataset.msg] };
      // design §4.5a **Due strip / Inbox board row** → **Snooze ▾** / **Done** on a board row (§4.4, TD-069
      // step 3): the host agent's one-line edit, committed in that repo. The row sends back what the
      // reader gave it — board, line, text — so the agent can refuse a line that has moved on.
      if (action === "board") {
        // …and its id (§4.4 *A board line's id*, TD-603), by which the agent finds the line first
        body = { action: b.dataset.boardAct, board: b.dataset.board, line: Number(b.dataset.line), text: lineText(b), key: b.dataset.key || "" };
        // the fold's *now* (§4.5a, TD-1349) sends no date: the agent writes its own today, which shows the line
        if (body.action === "snooze" && b.dataset.when !== "now") {
          const due = boardDue(b.dataset.when);
          if (!due) return;
          body.due = due;
        }
        // **answers** / **Go with it** (§4.4 *Decide*, TD-255): the answer pressed, and the item's
        // answers as the reader gave them to the row — the agent holds the one to the other
        if (body.action === "decide") { body.answer = b.dataset.answer; body.answers = JSON.parse(b.dataset.answers || "[]"); }
        // **Not clear** (TD-1853): the fixed answer whatever the line offers, and the line's kind for the count
        if (notClear) { body.not_clear = true; body.kind = b.dataset.kind || "decide"; }
      }
      // §4.5a **Inbox row: state**: a state row's snooze. It is keyed on the record **and the row
      // kind** — the home has no mail entry to hang it on — and no `until` is the clear.
      if (action === "attention_snooze") {
        body = { id: b.dataset.sid, kind: b.dataset.row };
        // the restart row's **Dismiss** (§4.5a, TD-103): the store keeps `dismissed:<the mark's at>`
        if (b.dataset.until) body.until = b.dataset.until;
        if (b.dataset.when && b.dataset.when !== "now") {  // *now*: no `until`, the clear
          const until = snoozeUntil(b.dataset.when);
          if (!until) return;
          body.until = until;
        }
      }
      if (action === "control-add") {
        const who = prompt("Which session may act on this one? (its id or name from ao status)");
        if (!who) return;
        action2 = "controllers"; body = { add: [who.trim()] };
      }
      // design §4.5a **Resume** / **Resume with changes…** / **Reopen and push** (TD-081 step 2).
      // One press: the server builds the create from the record and answers either the new
      // session's id or the filled-in form to finish by hand — *it is not a guess*. **Resume with
      // changes…** and **Reopen and push** are the same route: the first asks for the form
      // outright, the second adds the page's own first prompt.
      // design §4.5a **Due strip / Inbox board row** → **Reply** (§4.4, TD-142): the mail composer, the
      // line quoted; what it sends is written on the line by `board_reply`. The row stays — a reply
      // is not Done — and the refresh brings it back with the reply on it. `refs` are the reader's,
      // handed as they came: the home mails each live lease holder on one of them (TD-142).
      if (action === "board_reply") {
        const m = await AO.compose({ to: at.name || "the board", reply: true, quote: atLine, item: atItem, row: AO.answerRow(b), keep: at.key || "", foot: at.foot || "" });
        if (!m) return;
        let refs = [];
        try { refs = JSON.parse(at.refs || "[]"); } catch (_) { refs = []; }
        pressed(m.text);
        const res = await act("person", "board", {
          action: "reply", board: at.board, line: Number(at.line), text: atLine, key: at.key || "", reply: m.text, refs,
          ...(at.pair ? { hand: { repo: at.repo, head: at.head } } : {}),
        }, opPress);
        if (res.decided) {
          // words that filled a form decided the line (§4.4 *A Reply that fills a form decides*, TD-1698): drawn
          // decided by the answer the call returns, the Queue card's item to *Waiting on them* on the re-read
          const r = fresh(), f = msgOf && AO.inflight[msgOf];
          if (r) { r.querySelectorAll(".st.boardreply[data-drawn]").forEach((x) => x.remove()); AO.qcardOff(r, msgOf); }
          if (f) f.kind = "decided";
          answered(`decided: ${res.decided} · ${AO.today()}`);
          AO.pressDrawn(clock);  // the decided line is the press's answer
          // a live look's Reply that filled *Not right* hands its entry on, as **Not right…** does
          if (at.pair) {
            const [handed, ok] = AO.handSaid(res);
            say(`decided: ${res.decided} — landed on the board on origin · ${handed}`, ok);
          } else say("decided — written on the board", true);
          if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
          return;
        }
        answered(m.text);  // the words without *landing…*: on the board now
        const to = (res.sent || []).map((x) => `${x.session} (holds ${x.ref})`).join(", ");
        say(to ? `written on the board · sent to ${to}` : res.note || "written on the board", true);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // design §4.5a **Works** / **Not right…** (§4.4 *Decide*, TD-255 slice 3): a live look's second
      // answer. The Reply composer opens with *Not right:* begun; what is sent is the `decide`, one
      // write. Then the page's second call hands an entry to the repo's techlead, as **Add entry…**
      // does (`entry_add`), its first line the item's head and the person's words — after the
      // decide has committed, and a refusal there is toasted: the decision stands.
      // §4.5a **<head>…** (TD-1557, built by TD-1699) generalises it: any form's press opens the box begun with its
      // head and sends the `decide` with the words as typed and `form`, its index — the agent puts the head back, the
      // page matches nothing. Only the live look's pair (`data-pair`) hands an entry on: a **Hold…** hands nothing.
      if (action === "board_notright") {
        const begun = at.begun || "Not right: ";
        const m = await AO.compose({ to: at.name || "the board", reply: true, quote: atLine, text: begun, item: atItem, row: AO.answerRow(b), keep: at.key || "" });
        if (!m) return;
        const said = m.text.split(/\s+/).filter(Boolean).join(" ");
        AO.formFilled(said, begun);
        pressed(said);
        const res = await act("person", "board", {
          action: "decide", board: at.board, line: Number(at.line), text: atLine, key: at.key || "",
          answer: said, answers: JSON.parse(at.answers || "[]"), form: Number(at.form || 1),
          ...(at.pair ? { hand: { repo: at.repo, head: at.head } } : {}),
        }, opPress);
        const answer = res.decided || said;  // the filled answer the call returns, never the words sent
        answered(`decided: ${answer} · ${AO.today()}`);  // the decided line on the decide's answer, the toast after both
        AO.pressDrawn(clock);  // …which is the press's answer
        if (!at.pair) {
          say(`decided: ${answer} — landed on the board on origin; the item stays, as its session's work order`, true);
        } else {
          const [handed, ok] = AO.handSaid(res);
          say(`decided: ${answer} — landed on the board on origin · ${handed}`, ok);
        }
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // design §4.5a **Inbox row: ledger entry** (TD-565): an answer sends its index, **Go with it** the
      // default, **Reply** the composer's words — each `ledger_decide`, one decided line written on the
      // repo's board. The row leaves on the press, its toast waiting (§4.5 screen 6 rule 4, TD-1321).
      if (action === "ledger" || action === "ledger_reply") {
        const want = { repo: at.repo, id: at.ref };
        // **Done…** / **Back to design…** on any open row (§4.5 screen 12 *any open row*, TD-905): a box for
        // one line of words, then the road — the home tells the entry's holders and its PR's reader, then
        // writes *done — <words>* or *back to design — <words>* as one decided line
        if (at.road) {
          const m = await AO.compose({ to: at.name || "the board", reply: true, quote: at.quote, empty: true, item: atItem, row: AO.answerRow(b) });
          if (!m) return;
          want.road = at.road; want.words = m.text;
          if (qt) qpressed(); else pressed();
          const res = await act("person", "ledger", want, opPress);
          if (qt) qanswered(); else answered();
          const told = (res.told || []).length ? ` · told ${res.told.join(", ")}` : "";
          say(`decided: ${res.decided || at.road} — written on the board on origin, ${at.ref}'s work order${told}`, true);
          if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
          return;
        }
        if (lifting && at.liftReply) {
          // a `blocked` outcome's **Lift the hold** (§4.4 *The outcome's lift and reply*, TD-1879, drawn by TD-1843):
          // one request, the entry's lift and then the plain reply on the question; a reply that fails after a
          // written lift is no refusal, so its words are the refused case's with nothing claimed unsent
          want.lift_reply = at.liftReply;
          want.builds = liftBuilds(at);  // Go now's held builds, an empty list under a plain Lift (TD-2027)
          pressed();
          const res = await act("person", "ledger", want, opPress);
          answered();
          if (res.failed) {
            const words = `The hold on ${at.ref} is lifted; telling ${at.name || "its asker"} failed: ${res.failed}`;
            // the item comes back on the re-read, unreplied and without its Lift, carrying these words
            // …in the refused case's lifetime: the card's hold ends with it, as a refusal's does
            if (msgOf) { AO.pressErrs[msgOf] = AO.pressErr(words, true, atSig); delete AO.inflight[msgOf]; AO.qcardBack(msgOf); }
            refusedOn = true;
            say(words, false);
          } else say(res.gone ? `${at.ref} is no longer held — ${at.name || "its asker"} is told` : `${liftedWords(at.ref, res)} — ${at.name || "its asker"} is told`, true);
          if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
          return;
        }
        if (lifting) {
          // the fixed-words branch's lift: `lift` alone, no words (TD-1831); a tree row's ⋯ takes the `qt` path
          want.lift = true;
          want.builds = liftBuilds(at);  // Go now's held builds, an empty list under a plain Lift (TD-2027)
          if (qt) qpressed(); else pressed();
          const res = await act("person", "ledger", want, opPress);
          if (qt) qanswered(); else answered();
          say(res.gone ? `${at.ref} is no longer held` : liftedWords(at.ref, res), true);
          if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
          return;
        }
        if (action === "ledger_reply") {
          const m = await AO.compose({ to: at.name || "the board", reply: true, quote: at.quote, item: atItem, row: AO.answerRow(b), text: at.begun || "" });
          if (!m) return;
          want.words = m.text;
          // a form's Reply (§4.5a **<head>…**, TD-1699): its index beside the words, the head put back by the agent
          if (at.form) { AO.formFilled(m.text, at.begun); want.form = Number(at.form); }
        } else if (notClear) want.not_clear = true;  // **Not clear** (TD-1853): the server writes its fixed words
        else if (b.dataset.words) want.words = b.dataset.words;  // Done, Lift the hold: fixed words (TD-771)
        else if (b.dataset.go) want.go = true;
        else want.answer = Number(b.dataset.index);
        pressed();
        const res = await act("person", "ledger", want, opPress);
        answered();
        say(`decided: ${res.decided || at.answer} — written on the board on origin, ${at.ref}'s work order`, true);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // design §4.5a *Inbox row: ledger entry* → **Start session** / **Open session** (TD-678), and a Queue card's
      // (TD-912): one press —
      // the session that holds the entry or its name (`focus`), the one it started (`id`), or the New
      // session form filled in with the reason (`form`), as **Resume**'s press lands
      if (action === "ledger_start") {
        pressed();
        const op = AO.mintKey();
        AO.opMineAdd(op);
        const got = await fetch("/api/ledger/start", {
          method: "POST", headers: { "content-type": "application/json" },
          // a Queue card's press names its card (TD-912): the road checks the entry is the card's `start`; an
          // item's names the item too (TD-1246), which the prompt names first
          body: JSON.stringify({
            repo: b.dataset.repo, id: b.dataset.ref, op, wait: AO.OP_WAIT,
            ...(b.dataset.card ? { card: b.dataset.card } : {}), ...(b.dataset.item ? { item: b.dataset.item } : {}),
            // the grouped steps' press (TD-3497): a card and an item for each line the box showed
            ...(b.dataset.steps ? { items: AO.qStepsItems(b) } : {}),
          }),
        });
        if (!got.ok) { let t = got.statusText; try { t = (await got.json()).detail || t; } catch (e) {} throw new Error(t); }
        const r = await AO.startedOr(await got.json(), opPress);
        if (r.form) { say(`start session needs the form: ${r.why}`, true); moving = true; location.href = r.form; return; }
        if (r.lost) { say(r.why, true); if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage(); return; }
        const to = `/focus/${r.focus || r.id}${AO.poppedId ? "?window=1" : ""}`;
        // an item's **Open session** puts its id on the clipboard for the person to paste, typing nothing into the
        // session (§4.5 screen 12 *Started from an item*); refused (plain http off localhost), the toast shows it
        if (r.focus && b.dataset.item) {
          try { await navigator.clipboard.writeText(b.dataset.item); }
          catch (e) {
            if (row && row.isConnected) AO.unPend(row);  // the page stays: its row is pressable again
            AO.toast(`copy ${b.dataset.item} — the browser refused the clipboard`, false, to, false, true);
            return;
          }
          say(`${b.dataset.item} copied — paste it into your session`, true);
        }
        if (!r.focus) say(`started ${r.name || r.id} on ${b.dataset.item || b.dataset.ref}`, true);
        moving = true;
        location.href = to;
        return;
      }
      if (action === "board_add") {
        // a refused send leaves the dialog open: its refusal is that send's answer, and a send again a press of its own
        const res = await AO.boardAdd(b, pressed, () => AO.pressDrawn(clock, { refused: true }), clock);
        if (!res) return;
        say(res.dismiss_refused
          ? `on the board, committed — but the entry stayed: ${res.dismiss_refused}`
          : "on the board — landed on origin; the entry is dismissed", true);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // §4.5a **card: Switch profile…** (TD-2841): the dialog first, then the kill and the resume under the pick; a start
      // the agent refused after the kill lands on Resume with changes…'s form, as a Resume that cannot be silent does
      if (action === "switch-profile") {
        const pick = await AO.switchProfile(id, b.dataset.name || id, b.dataset.hold || "");
        if (!pick) return;
        pressed();
        const r = await act(id, "switch_profile", { profile: pick });
        if (r.form) { say(`killed, not started under ${pick}: ${r.why}`); moving = true; location.href = r.form; return; }
        say(`switched to ${r.profile} — same name, same record, its conversation carried over`, true);
        moving = true;
        location.href = `/focus/${r.id}${AO.poppedId ? "?window=1" : ""}`;
        return;
      }
      if (action === "resume-form") {
        pressed();
        const r = await act(id, "resume", { form: true });
        moving = true;
        location.href = r.form || `/new`;
        return;
      }
      if (action === "resume" || action === "reopen-push") {
        pressed();
        const r = await AO.startedOr(await act(id, "resume", { push: action === "reopen-push" }, opPress), opPress);
        if (r.form) { say(`resume needs the form: ${r.why}`, true); moving = true; location.href = r.form; return; }
        if (r.lost) { say(r.why, true); if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage(); return; }
        say("resumed — same name, same record, its mail came with it", true);
        moving = true;
        location.href = `/focus/${r.id}${AO.poppedId ? "?window=1" : ""}`;
        return;
      }
      // §4.5a **Have a session do it** on a line naming its `Doer:` (§4.5 screen 12, TD-1660): the row stays
      // *handing…* in place until the route's one answer — taken, the row leaves; fallen back, it is drawn decided as
      // the decide press draws it; possibly sent, the Done refused or the look failed, it comes back open with the
      // words on its error line
      if (key === "board_hand") {
        pressed();
        let res;
        try {
          res = await act(id, "board", body);
        } catch (e) {
          refusedOn = true;
          const m = e.message || String(e);
          // the ask possibly sent or the Done refused: *hand-off not finished*; the keyless and failed-look words as
          // the route gives them; a refusal before anything was sent (no lane to fall back to either) wrote nothing
          const words = /^(sent without its key|could not check whether this was handed)/.test(m) ? m
            : /^(the hand-off may have been sent|handed to )/.test(m) ? `hand-off not finished: ${m}` : `not handed: ${m}`;
          say(words);
          // only a refusal before anything was sent wrote nothing
          const err = AO.pressErr(words, !/^not handed: /.test(words), atSig);
          if (msgOf) AO.pressErrs[msgOf] = err;
          AO.drawPressErr(fresh(), err);
          if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
          return;
        }
        const r = fresh();
        if (res.end === "taken") {
          if (r) { AO.qcardOff(r, msgOf); AO.handRing(r); AO.qPressDrawn(r); r.remove(); }
          if (msgOf) AO.inflight[msgOf] = { leaves: true, verb: AO.pressVerb(key), kind: "left", until: Date.now() + 60000 };
          left = true;
        } else {
          const text = `decided: have a session do it · ${AO.today()}`;
          if (msgOf) AO.inflight[msgOf] = { leaves: false, verb: AO.pressVerb(key), kind: "decided", text, out: false, until: Date.now() + 60000 };
          if (r) { AO.unPend(r); AO.drawDecided(r, text); AO.qcardOff(r, msgOf); }
        }
        say(res.toast || "handed", !res.red);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      pressed(key === "board_decide" ? body.answer : undefined);
      const res = await act(id, action2 || action, body, opPress);
      // the mode switch's answer carries the record's mode: the Focus page drawing it draws it now (§4.5 *Focus
      // watches*, TD-2444), not when its events stream catches up
      if (action === "mode" && res && res.mode && typeof AO.modeAnswered === "function") AO.modeAnswered(id, res.mode);
      // a scheduled Focus page (§4.5 screen 6 rule 2, TD-1997), which wires no delta: its Start now and time move and
      // its controller chips reload at the response, the reload drawing the effect — a move to now with no toast, the
      // drawn wait its answer, the others' said once on the loaded page; its Cancel goes where Forget on its own Focus
      // goes, and in a popped window keeps the page, says it is forgotten and looks no more
      if (AO.scheduledId && id === AO.scheduledId) {
        if (action === "start" || action === "uncontrol") {
          const toNow = action === "start" && String(body.at || "").trim().toLowerCase() === "now";
          const words = action === "start" ? (res.start_note ? `${res.start_note} — the agent starts it then` : "starts on the next tick")
            : `under: ${(res.controllers || []).join(", ") || "nobody"}`;
          if (!toNow) try { sessionStorage.setItem(`ao.focussaid.${id}`, words); } catch (e) { /* the toast is lost */ }
          moving = true; location.reload(); return;
        }
        if (action === "close") {
          clearInterval(AO.scheduledLook);  // no look reloads the forgotten record under the way out
          if (!AO.poppedId) { moving = true; location.href = "/"; return; }
          if (markKey) { AO.pressEnd(markKey); markKey = ""; }
          ["#fscheduled", "#closebtn"].forEach((sel) => { const el = $(sel); if (el) el.classList.add("hidden"); });
          AO.focusForgotten(AO.scheduledName || id);
          return;
        }
      }
      if (key === "board_decide") answered(`decided: ${body.answer} · ${AO.today()}`);
      if (action === "restart") {
        // a seat at its fill ceiling: cleared, nothing started — `ao restart`'s words (§4.5a, TD-1422)
        say(res.seat ? `${res.seat} · fills exhausted cleared — rule 3 fills it when it is due`
          : `restarted from its launch record, as it was started — ${res.unattended ? "unattended" : "attended"}`, true);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
      }
      if (action === "remove") { const c = $(`#card-${CSS.escape(id)}`); if (c) { AO.handRing(c); c.remove(); } if (location.pathname.startsWith("/focus/") && !AO.poppedId) { moving = true; location.href = "/"; } }
      if (action === "allow" || action === "deny") say(`${action}${body.reason ? " with your reason" : ""}: sent through the hook`, true);
      if (action === "drop") say(`${b.dataset.ref}: dropped`, true);
      if (action === "wrapup") say("wrap-up sent — it finishes, pushes and reports; you close it when Ready to close passes", true);
      // an orphaned question's answer (§4.10, TD-216): no reply entry — the home wrote it on the board
      // and mailed the holders, and `note` is its sentence, the row's standing as a result
      // (a build stage's look answered Works writes no board: `works` says so, TD-2562)
      const orphanNote = ["reply", "answer", "gowithit"].includes(action) && (res.board || res.works) ? res.note : "";
      if (orphanNote) say(orphanNote, true);
      else if (action === "message" || action === "reply") say(`mailed to ${(res.delivered || []).join(", ")} — lands in the inbox, nothing typed`, true);
      if (action === "answer" && !orphanNote) say(`answered ${(res.delivered || []).join(", ")} — the reply is the answer you pressed`, true);
      // a lifting answer to an `ask --lift` (§4.10 *An `ask` that lifts the person's gate*, TD-1833)
      const liftedRef = (r) => String(r || "").split("#").pop();
      if (["answer", "reply"].includes(action) && res.lifted) say(`hold lifted on ${liftedRef(res.lifted)}`, true);
      else if (["answer", "reply"].includes(action) && res.lifted_before) say(`${liftedRef(res.lifted_before)} was no longer held`, true);
      if (action === "unmail") {
        say(res.declined ? "declined — the sender is told (design §4.10)"
          : res.closed_reason === "withdrawn" ? "withdrawn by its sender — removed"
          : "deleted from this inbox", true);
      }
      if (["message", "reply", "answer", "unmail"].includes(action) && typeof AO.refreshInbox === "function") AO.refreshInbox();
      if (action === "snooze") say(b.dataset.when === "now" ? "back in its section" : "snoozed — it comes back at that time; the sender is not told", true);
      if (action === "hand_look") {
        say(`sent to ${b.dataset.name || res.to || "the reviewer"} — set aside until it reports, then back with its reading`, true);
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
      }
      if (action === "pause") say("paused — the sender is told not to take its default yet", true);
      if (action === "resume") say("resumed — the clock runs again, with what was left", true);
      if (action === "gowithit" && !orphanNote) say("go with it — the sender takes its default now", true);
      // **Not clear** (TD-1853): back to the writer the reply names — the asker, or the session that passed it up
      if (action === "notclear") say(`marked Not clear — back to ${res.writer && res.writer !== "-" ? res.writer : "its writer"} to rewrite`, true);
      // the wire name stays `identity_ack`; the control is **Dismiss** (§4.5a, renamed 2026-09-20)
      if (action === "identity_ack") say("dismissed — the agent's log keeps every alarm, a line each", true);
      if (action === "identity_log") say(`logged → ${(res.to && (res.to.name || res.to.id)) || b.dataset.to || "its controller"}: it owes you an outcome on them`, true);  // `to` is {id, name}
      if (action === "promote" && res.green) say(`promoting ${res.repo} to ${String(res.sha || "").slice(0, 7)}, ${res.behind} behind main — no hold, auto goes on: a note says when it is live`, true);
      else if (action === "promote") say(`promoting ${res.repo} to ${String(res.sha || "").slice(0, 7)}${res.checks && res.checks !== "green" ? ` — checks read ${res.checks}, pressed through` : ""}: a note says when it is live`, true);
      // the Queue's promote line (TD-2406): its own accepted press hides the button and draws what it started
      if (action === "promote" && atPromote) AO.qPromotePressed(atPromote, String(res.sha || b.dataset.sha || ""), String(res.started || ""));
      if (action === "ci_rerun") say(`re-run asked of ${res.asked} run${res.asked === 1 ? "" : "s"} in ${res.owner || b.dataset.owner}${res.refused ? ` — GitHub refused ${res.refused}${res.why ? `: ${res.why}` : ""}` : ""}; the row stays while they run`, !res.refused);
      if (action === "ci_rerun" && typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
      if (action === "clear_work") say(res.cleared ? `dismissed — ${(res.ids || []).join(", ") || "those entries"} will not ask again; a later entry does` : "nothing was waiting any more", true);
      if (action === "pr_hand") say(b.dataset.toast, true);
      if (action === "killed_dismiss") say("dismissed — no session changed; an ended one keeps its Resume on its card", true);
      if (action === "clear_mark") say(!(res.cleared || []).length ? "nothing was standing any more" : res.kind === "held" ? "dismissed — the crossings stay on the record; the next one is a note again" : "dismissed — the read stays on the record; a later failing read is a row again", true);
      if (action === "suspend") say(`${b.dataset.name || "it"} is suspended — only you lift it, by resuming it or forgetting it`, true);
      if (action === "board" && body.action === "decide") say(`decided: ${body.answer} — landed on the board on origin; the item stays, as its session's work order`, true);
      else if (action === "board" && body.action === "snooze" && !body.due) say(res.pr ? "back in its section — landed on the board on origin" : "back in its section — the board already said so", true);
      else if (action === "board") say(body.action === "done" ? "checked off — landed on the board on origin" : `snoozed to ${body.due} — landed on the board on origin`, true);
      if (action === "dismiss") say(`dismissed ${(res.dismissed || body.msg || []).length || 1} — the sender is told where one was owed`, true);
      if (action === "attention_snooze" && String(res.snoozed_until || "").startsWith("dismissed:")) say("dismissed — the mark stays on the record, and a new one comes back as a new row", true);
      else if (action === "attention_snooze") say(res.snoozed_until ? "snoozed — the row comes back at that time; the state itself is untouched" : "back in its section", true);
      // the state is answered, so the row is gone: it is taken out here rather than waited for, and
      // the refresh below puts back whatever the record actually says. **Suspend is the exception**
      // (§4.8a): it acts on the session and *leaves the row standing* — the alarm is still there to
      // be answered — so the row is refreshed in place rather than taken out from under the person.
      // A **decide** leaves its row standing too (§4.4 *Decide*: a decided item is not done): the
      // refresh redraws it reading *decided*, and the ring stays where the person pressed.
      // A row the press took away left with it (`pressed`); one that stays — Suspend, a decide — is
      // redrawn by the refresh, which puts back whatever the record actually says.
      if ((staterow || id === "person") && typeof AO.refreshInboxPage === "function") {
        if (document.activeElement === b) b.blur();
        AO.refreshInboxPage();
      }
      if (action === "grants") say(`grants: ${(res.capabilities || []).join(", ") || "none"}`, true);
      if (action === "stop") say(res.stop_note || "no stop time: nothing will stop this session", true);
      if (action === "start") say(res.start_note ? `${res.start_note} — the agent starts it then` : "starts on the next tick", true);
      if (action2 === "controllers") {
        say(`under: ${(res.controllers || []).join(", ") || "nobody"}`, true);
      }
    } catch (e) {
      refusedOn = true;
      // Answered twice — two tabs, or the tool timed out into its own dialog between the poll and
      // the press — is not a failure to shout about: the state is simply no longer pending, and
      // the refresh below shows what it is now (design §4.5a **Inbox row: state**).
      if (staterow && /no pending permission/i.test(e.message)) {
        say("already answered — nothing was sent twice", true);
        if (!left) { AO.handRing(staterow); AO.qPressDrawn(staterow); staterow.remove(); }
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // a ⋯'s refusal (TD-1321 slice 2): the state cell as it was, its ⋯ on, the card's ledger item back on the refresh
      // with its error line
      if (r4 && qt && !(AO.inflight[qled] && AO.inflight[qled].until)) {
        const words = `${r4[1]}: ${e.message}`;
        say(words);
        const t = AO.qFind(qkey); if (t) AO.unDrawQState(t);
        AO.pressErrs[qled] = AO.pressErr(words, AO.maySent(e), atSig, e && e.op); delete AO.inflight[qled];
        AO.qcardBack(qled);  // the card's pill, look and summary back at once (TD-1461)
        if (typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();
        return;
      }
      // rule 4's refusal (TD-1321): the row as it was, pressable, its error line and the toast in the same words —
      // *not decided: …*, *not replied: …*, *not done: …*, *not sent back to design: …* — never *<control> failed*,
      // which cannot tell a board decide from a board Done; a row the press took away comes back on the refresh
      // …but an error after the answer landed is not a refusal: the drawn result stands
      if (r4 && row && !(msgOf && AO.inflight[msgOf] && AO.inflight[msgOf].until)) {
        const words = `${r4[1]}: ${e.message}`;
        say(words);
        if (msgOf) {
          AO.pressErrs[msgOf] = AO.pressErr(words, AO.maySent(e), atSig, e && e.op);
          AO.qcardBack(msgOf);  // the card's pill, look and summary back at once (TD-1461)
          const r = fresh();
          if (r && drawn) { AO.unDraw(r); AO.drawPressErr(r, AO.pressErrs[msgOf]); }
        }
        if ((staterow || left) && typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();  // put the row back
        return;
      }
      const named = { identity_log: "Log TD", board_reply: "Reply", board_add: "Put on the board", board_notright: "Not right…", ledger: "Decide", ledger_reply: "Reply", ledger_start: "Start session", "shell-here": "Open shell here", notclear: "Not clear" };
      // a control is not its wire name: one carrying `data-verb` (Open session shares Start session's `ledger_start`) and
      // a press with no row are named by their own label, read at the press (TD-1997)
      const name = b.dataset.verb || markKey ? atLabel || named[action] || action : named[action] || action;
      say(`${name} failed: ${e.message}`);
      // §4.5a *Inbox row: orphaned question* (TD-216): a refused write is drawn on the row, which stays.
      // Only the presses that write the board line are writes (TD-234): a failed Snooze or Delete
      // wrote nothing, and its toast says so in its own words
      const writes = ["reply", "answer", "gowithit", "ledger", "ledger_reply"].includes(action);
      const err = AO.pressErr(writes ? `not written: ${e.message}` : `not ${PRESS_NOT[key] || AO.pressVerb(key).replace(/…$/, "")}: ${e.message}`, AO.maySent(e), atSig, e && e.op);
      if (writes) AO.drawPressErr(b.closest(".mailrow"), err);
      // the Queue's promote line (TD-2406): a refusal draws its words in place, the button kept
      if (action === "promote" && atPromote) AO.qPromoteRefused(atPromote, `not promoted: ${e.message}`);
      // a row the press took away comes back with the next refresh, carrying the refusal on its error
      // line until its next press or a reload — the page holds it, nothing at the home does (TD-340)
      if (row && row.dataset.msg && (left || writes)) AO.pressErrs[row.dataset.msg] = err;
      if ((staterow || left) && typeof AO.refreshInboxPage === "function") AO.refreshInboxPage();  // put the row back
    } finally {
      // a rule 4 press that was answered keeps its entry a minute (`until`), so a lagging board reading does not draw
      // the answers back; every other press, and a refusal, lets it go here
      if (msgOf && AO.inflight[msgOf] && !AO.inflight[msgOf].until) delete AO.inflight[msgOf];
      if (qkey) delete AO.inflight[qkey];  // a ⋯'s state cell is the re-read's once answered
      if (qled && AO.inflight[qled] && !AO.inflight[qled].until) delete AO.inflight[qled];
      if (waiting) say(PRESS_NOT[key] || "done", true);  // a press whose answer said nothing of its own
      if (row && !left && row.isConnected && row.classList.contains("pending")) AO.unPend(row);
      // a no-row press ends at its answer, its key dropped; one whose answer moves the page stays marked as it goes
      // a delta-ended one (kill, close, mode, a card's start, allow, deny, restart; the Focus page's grants, uncontrol
      // and drop) ends at the first redraw that draws its effect, or 5 s on; a refusal ends any at once
      if (markKey && !moving) AO.pressAnswered(markKey, refusedOn);
      else if (markKey) delete AO.inflight[markKey];
      // a refused press draws its refusal and ends its card's hold: the values that waited are drawn with it
      if (refusedOn && atCard) document.dispatchEvent(new CustomEvent("ao:refused", { detail: { card: atCard } }));
      clock.refused = refusedOn; clock.moving = moving;
      AO.pressTimed(clock);
    }
  });

  // **All done** on the grouped steps (§4.5a *Queue page, Recently completed*, §4.5 screen 12 *The grouped steps*,
  // TD-3497): asks once, then closes every line the box lists, the folded ones too, none the picks hide and none that
  // came after, one at a time by each line's own **Done** road (`/api/person/board`), going on past a refusal. A line
  // closed meanwhile counts as closed; the rest stay under *n of m not closed: <why>* with **Try again**. By repo: a
  // whole draw replaces the box.
  AO.qSteps = {};  // repo → {running, done, run, total, left: [line], why}
  // the lines the box lists now: the rows drawn that the picks pass and that are not *gone*
  const qStepRows = (box) => $$(".qstep:not(.qoff) .mailrow[data-msg]", box).filter((r) => !r.closest(".qgone"));
  // **Start session**'s cards and items: those of the lines listed at the press
  AO.qStepsItems = function (b) {
    const listed = new Set(qStepRows(b.closest(".qsteps")).map((r) => r.closest(".qstep").dataset.item));
    return JSON.parse(b.dataset.steps).filter((x) => listed.has(x.item));
  };
  // a box's words are read off its rows, so a line that leaves by any road (its own **Done** among them) leaves the
  // heading's count and *not closed* with it
  const qStepsWatched = new WeakSet();
  const qText = (el, words) => { if (el && el.textContent !== words) el.textContent = words; };
  function qStepsBox(box) {
    const st = AO.qSteps[box.dataset.steps], said = $("[data-steps-said]", box), all = $("[data-steps-all]", box);
    const n = qStepRows(box).length, noun = $("[data-steps-noun]", box), rest = $(".qsteps-rest", box);
    qText($("[data-steps-n]", box), String(n));
    if (noun) qText(noun, n === 1 ? noun.dataset.one : noun.dataset.many);
    if (rest) qText($("summary", rest), `${qStepRows(rest).length} more`);
    if (all) all.disabled = !!(st && st.running);
    if (!said) return;
    // a refused line still on the page, hidden by the picks or not
    const left = st ? st.left.filter((ln) => $(`.qstep .mailrow[data-msg="${CSS.escape(ln.msg)}"]`, box)).length : 0;
    const words = !st ? "" : st.running ? `closing ${Math.min(st.done + 1, st.run)} of ${st.run}…`
      : left ? `${left} of ${st.total} not closed: ${st.why}` : "";
    const drawn = `${st && st.running ? 1 : 0} ${words}`;
    if (said.dataset.drawn === drawn) return;  // **Try again** keeps the focus it holds
    said.dataset.drawn = drawn; said.hidden = !words; said.textContent = words;
    if (words && !st.running) {
      const again = document.createElement("button");
      again.type = "button"; again.className = "btn sm ghost"; again.dataset.stepsRetry = ""; again.textContent = "Try again";
      said.append(" ", again);
    }
  }
  AO.qStepsDraw = function (root) {
    $$(".qsteps[data-steps]", root || document).forEach((box) => {
      const lines = $(".qsteps-lines", box);
      if (lines && !qStepsWatched.has(box)) {
        qStepsWatched.add(box);
        new MutationObserver(() => qStepsBox(box)).observe(lines, { childList: true, subtree: true, attributeFilter: ["class"] });
      }
      qStepsBox(box);
    });
  };
  // a line as the press reads it off its row: what its own **Done** would send, and its signature
  const qStepLine = (row) => {
    const d = row.querySelector('[data-board-act="done"]');
    return d && { msg: row.dataset.msg, was: row.dataset.sig || "",
      body: { action: "done", board: d.dataset.board, line: Number(d.dataset.line), text: lineText(d), key: d.dataset.key || "" } };
  };
  const qStepRow = (msg) => document.querySelector(`.qstep .mailrow[data-msg="${CSS.escape(msg)}"]`);
  // `held`: refused lines the picks hide from a **Try again**, which stay refused; `why` is theirs
  AO.qStepsRun = async function (repo, lines, closedLine, held = [], why = "") {
    const st = AO.qSteps[repo] = { running: true, done: 0, run: lines.length, total: lines.length + held.length,
      left: [...held], why };
    const guard = (ev) => { ev.preventDefault(); ev.returnValue = ""; };
    window.addEventListener("beforeunload", guard);
    AO.qStepsDraw();
    for (const ln of lines) {
      // the row stays, marked, while its line is being closed: it leaves as the line closes, and stays where it will not
      const row = qStepRow(ln.msg);
      if (row) AO.markPending(row, AO.pressVerb("board_done"));
      AO.inflight[ln.msg] = { leaves: false, verb: AO.pressVerb("board_done") };
      let closed = true;
      try {
        await AO.timePress("board_done", async (clock) => {
          AO.pressSent(clock, "board_done");
          await act("person", "board", ln.body, { was: ln.was, msg: ln.msg, clock });
        });
      } catch (e) {
        closed = closedLine.test(e.message);
        if (!closed) { st.left.push(ln); st.why = e.message; }
      }
      const now = qStepRow(ln.msg);
      if (closed) {
        AO.inflight[ln.msg] = { leaves: true, verb: AO.pressVerb("board_done"), kind: "left", until: Date.now() + 60000 };
        if (now) { AO.qcardOff(now, ln.msg); now.remove(); }
      } else {
        delete AO.inflight[ln.msg];
        if (now) AO.unPend(now);
      }
      st.done++;
      AO.qStepsDraw();
    }
    st.running = false;
    window.removeEventListener("beforeunload", guard);
    AO.qStepsDraw();
    AO.toast(st.left.length ? `${st.left.length} of ${st.total} not closed: ${st.why}` : `checked off ${st.run}`, !st.left.length);
  };
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-steps-all], [data-steps-retry]");
    if (!b) return;
    const box = b.closest(".qsteps[data-steps]");
    if (!box) return;
    const repo = box.dataset.steps, was = AO.qSteps[repo];
    if (was && was.running) return;
    const closedLine = new RegExp(box.dataset.closed), rows = qStepRows(box);
    if (b.hasAttribute("data-steps-retry")) {
      if (!was) return;
      const listed = new Set(rows.map((r) => r.dataset.msg));
      const again = was.left.filter((ln) => listed.has(ln.msg));
      // a refused line that has since left the page is no longer refused; one the picks hide stays so
      const held = was.left.filter((ln) => !listed.has(ln.msg)
        && $(`.qstep .mailrow[data-msg="${CSS.escape(ln.msg)}"]`, box));
      if (again.length) AO.qStepsRun(repo, again, closedLine, held, was.why);
      return;
    }
    // the lines the box lists at the press: a row already pressed or gone is no line of it
    const lines = rows.filter((r) => !r.classList.contains("pending")).map(qStepLine).filter(Boolean);
    if (!lines.length || !confirm(`Check off all ${lines.length} of these? Each lands on origin by shiftlead's own pull request.`)) return;
    AO.qStepsRun(repo, lines, closedLine);
  });

  // design §4.5a **Inbox row: details** (§4.10 *How a message to a person is written*; TD-138):
  // which rows' *details* the person has opened, by entry id. The poll replaces rows, so the set is
  // put back after each swap (`reopenFolds`); it lives as long as the page and is never stored —
  // a fold is not state. Both ways (§4.5a *Inbox board row: detail block*, TD-312): a board row with
  // answers is drawn with its fold open, so a poll would open again what the person shut. Recorded
  // from the person's press on the summary, never from `toggle`, which a fold drawn open fires too;
  // the capture runs before the summary's own toggling, so `d.open` is the state being left.
  const foldsOpen = new Set(), foldsShut = new Set();
  AO.pressedFold = (id) => foldsOpen.has(id) || foldsShut.has(id);
  AO.shutFold = (id) => foldsShut.has(id);
  // a fold the page opened for the person (the find, TD-3761): kept open through re-reads, theirs to shut
  AO.holdFoldOpen = (id) => { foldsShut.delete(id); foldsOpen.add(id); };
  document.addEventListener?.("click", (ev) => {
    const s = ev.target && ev.target.closest && ev.target.closest("details.fold > summary, details.cardline > summary, details.qread > summary, details.qfold > summary, details.bfold > summary");
    const d = s && s.parentElement;
    if (!d || !d.dataset.fold) return;
    const id = d.dataset.fold;
    if (d.open) { foldsShut.add(id); foldsOpen.delete(id); } else { foldsOpen.add(id); foldsShut.delete(id); }
  }, true);
  // the board line's **show** (§4.5 screen 6 *The board's horizon*, TD-220): opens the *not shown*
  // fold beside it for this page view — the fold's own memory above — and writes no setting
  document.addEventListener?.("click", (ev) => {
    const a = ev.target && ev.target.closest && ev.target.closest("a.boardshow");
    if (!a) return;
    ev.preventDefault();
    const box = a.closest("#boardhorizon, .inboxpage"), d = box && box.querySelector("details.boardfold");
    if (d) { if (d.dataset.fold) { foldsShut.delete(d.dataset.fold); foldsOpen.add(d.dataset.fold); } d.open = true; d.scrollIntoView({ block: "nearest" }); }
  });
  // a re-topped Queue card's fold keys, from its old id to its new (§4.5 screen 12 *The page holds still*, TD-1761)
  AO.foldsRekey = function (from, to) {
    [foldsOpen, foldsShut].forEach((set) => [...set].forEach((k) => {
      if (k === from || k.startsWith(from + ":")) { set.delete(k); set.add(to + k.slice(from.length)); }
    }));
  };
  AO.reopenFolds = function (root) {
    // a Queue card's Read and its ✓ n done folds too (TD-911, TD-1315): a re-read never opens or shuts one
    (root ? $$("details.fold, details.cardline, details.qread, details.qfold, details.bfold", root) : []).forEach((d) => {
      if (foldsShut.has(d.dataset.fold)) d.open = false;
      else if (foldsOpen.has(d.dataset.fold)) { d.open = true; AO.fillFold(d); }
    });
    // a row a poll redrew keeps its links, from what its context knows, asking nothing (§4.6, TD-1108)
    (root ? $$(AO.PATH_ROWS, root) : []).forEach((row) => AO.linkItem(row, row, true));
  };
  // a menu (`details.more`: a Queue card's ⋯, a row's Snooze) the person has open when a re-read swaps the HTML
  // under it is opened again on the fresh copy (TD-1315), as a session card's delta keeps its menu (TD-121): keyed by
  // the nearest row or card around it and its place among that one's menus, so a read is never held back for it
  // and the key in it that held focus (its mark or a name) holds it again, so the ⋯'s keys (`AO.qDots`) still work
  const menuHome = (d) => d.closest && d.closest("[data-qid], [data-msg], [data-card]");
  const menuKeys = (d) => [$("summary", d), ...$$('.menu [role="menuitem"]', d)];
  // a home's own menus, never those of a row or item inside it (TD-1555): an index among these does not move when a
  // re-read reorders the items of a card
  const ownMenus = (home) => $$("details.more", home).filter((x) => menuHome(x) === home);
  AO.openMenus = function (root) {
    return (root ? $$("details.more[open]", root) : []).map((d) => {
      const home = menuHome(d);
      if (!home) return null;
      const [k, v] = home.dataset.qid ? ["qid", home.dataset.qid] : home.dataset.msg ? ["msg", home.dataset.msg] : ["card", home.dataset.card];
      return { k, v, i: ownMenus(home).indexOf(d), f: menuKeys(d).indexOf(document.activeElement) };
    }).filter(Boolean);
  };
  AO.reopenMenus = function (root, keys) {
    (keys || []).forEach(({ k, v, i, f }) => {
      const home = root && $(`[data-${k}="${CSS.escape(v)}"]`, root), d = home && ownMenus(home)[i];
      if (!d || menuHome(d) !== home) return;
      AO.fillMenu(d);  // a fresh copy is unfilled: its items first, so the index picks the same one (TD-3299)
      // focus goes back after the page's own `toggle` capture (which places the menu, and would move a focused mark's
      // focus to the first name), so the key the person was on is the one focused
      const el = f >= 0 && menuKeys(d)[f];
      if (el) d.addEventListener("toggle", () => el.focus({ preventScroll: true }), { once: true });
      d.open = true;
    });
  };
  // design §4.5 *Page loads* (*A row's folded details on a Queue card*, TD-891): a fold a Queue card draws
  // closed comes as its summary alone (`data-lazy`); its first open reads its body, `GET /api/fold?key=`,
  // the row renderer's own HTML. The bodies are kept by key while the page lives, so a fold a re-read swaps
  // in is filled at once from what was kept and read again; a key that names nothing says so.
  const foldBodies = new Map();
  AO.fillFold = async function (d) {
    if (!d || !d.dataset || !d.dataset.lazy || d.dataset.filled) return;
    const key = d.dataset.fold, put = (html) => {
      Array.from(d.children).forEach((c) => { if (c.tagName !== "SUMMARY") c.remove(); });
      d.insertAdjacentHTML("beforeend", html);
      // a fold inside the body (a board item's *in full*, TD-3415) keeps the person's press as any fold does
      (d.querySelectorAll ? $$("details.fold[data-fold]", d) : []).forEach((x) => {
        if (foldsShut.has(x.dataset.fold)) x.open = false; else if (foldsOpen.has(x.dataset.fold)) x.open = true;
      });
      const row = d.closest && d.closest(AO.PATH_ROWS);  // its paths, linked (§4.6, TD-1108)
      if (row && AO.linkItem) AO.linkItem(row, d, false);
    };
    d.dataset.filled = "1";
    if (foldBodies.has(key)) put(foldBodies.get(key));
    try {
      const r = await fetch(`/api/fold?key=${encodeURIComponent(key)}`);
      if (r.status === 404) { foldBodies.delete(key); put(`<div class="st">gone — reload</div>`); return; }
      if (!r.ok) throw new Error(String(r.status));
      const html = await r.text();
      foldBodies.set(key, html);
      put(html);
    } catch (e) {
      delete d.dataset.filled;  // the next open reads again
      if (!foldBodies.has(key)) put(`<div class="st">could not be read — open it again</div>`);
    }
  };
  document.addEventListener?.("toggle", (ev) => {
    const d = ev.target;
    if (d && d.matches && d.matches("details.fold[data-lazy][open]")) AO.fillFold(d);
  }, true);
  // The Focus panel's entry, folded as the Inbox row is: both halves were rendered by the server's
  // closed-subset renderer (`api_inbox`, `shaped`) — escaped text and its own few tags — so nothing
  // here composes markup from what a session wrote. An entry from an older UI without them is the
  // escaped text, whole, as before.
  AO.foldBody = function (e) {
    if (typeof e.lead_html !== "string") return `<div class="body">${esc(e.text)}</div>`;
    return `<div class="body md">${e.lead_html}</div>`
      + (e.rest_html ? `<details class="fold" data-fold="${esc(e.id)}"><summary>details</summary><div class="body md">${e.rest_html}</div></details>` : "");
  };

  // One mail entry, as the Focus Inbox panel shows it (design §4.5a **Focus Inbox**, §4.10):
  // sender (name, id on hover), kind, `about`, read/unread, age, an `ask`'s state, Reply and
  // delete. `owner` is the session whose inbox it sits in — the person inbox has the Inbox page's
  // rows instead, since 2026-09-19 (TD-069 step 1). No Reply on an entry the person sent: its
  // answer is the session's, which lands in the person inbox.
  // A `steer` carries the default it will take and lapses at its bound; an `ask` to the person
  // carries no bound at all and never expires; `system` is a sender and is never replied to
  // (design §4.10, 2026-09-19, TD-069 step 0).
  AO.mailEntry = function (e, owner) {
    const ask = e.kind === "ask" || e.kind === "steer";
    let st = "";
    if (ask) {
      st = e.closed_words ? esc(e.closed_words)
        : e.paused_at ? "paused · the clock is stopped"
        : (e.pending || []).length ? "addressee exited · pending"
        : e.bound ? `${e.kind === "steer" ? "lapses" : "open · bound"} ${esc(new Date(e.bound).toLocaleString())}`
        : "open · no bound";
    }
    const reply = (e.from === "person" || e.from === "system") ? ""
      : ` <button class="btn sm ghost" data-act="reply" data-id="${esc(owner)}" data-msg="${esc(e.id)}" data-from="${esc(e.from)}" data-name="${esc(e.from_name || e.from)}" data-quote="${esc(e.text)}" data-when-note="${esc(e.reply_when || "")}">Reply</button>`;
    const confirmText = "Delete this entry from this session's inbox? The sender keeps its copy.";
    return `<div class="mail${e.read_at ? "" : " unread"}" data-msg="${esc(e.id)}">`
      + `<div class="row gap"><span class="ref" title="${esc(e.from)} · ${esc(e.from_role || "")}">${esc(e.from_name || e.from)}</span>`
      + `<span class="st kind">${esc(e.kind)}</span>${e.about ? `<span class="st">re ${esc(e.about)}</span>` : ""}`
      + `<span class="grow"></span><span class="st">${e.read_at ? "read" : "unread"}</span>`
      + `<span class="st age" data-since="${esc(e.at || "")}">${fmtAge(e.at)}</span></div>`
      + (e.reply_to ? `<div class="st">reply to ${esc(e.reply_to)}</div>` : "")
      + AO.foldBody(e)
      + (e.default ? `<div class="st">unless you say otherwise: ${esc(e.default)}</div>` : "")
      // §4.9b *A question already waiting* (TD-1480): a move a count holds says why, as text
      + (e.waits && !e.closed_reason ? `<div class="st dflt routed">${esc(e.waits)}</div>` : "")
      + `<div class="row gap">${st ? `<span class="st${e.expired_at ? " expired" : ""}">${st}</span>` : ""}<span class="grow"></span>${reply}`
      + ` <button class="btn sm ghost" data-act="unmail" data-id="${esc(owner)}" data-msg="${esc(e.id)}" data-confirm="${confirmText}">Delete</button></div></div>`;
  };

  // design §4.5a Sessions top bar **Inbox** (§4.5 screen 6, TD-069 step 1). The control is a link to
  // `/inbox`, and its number is that page's **Needs you** section — computed server-side in one
  // place (`inbox_sections`), so the top bar and the page cannot disagree. No session record holds
  // the person inbox, so nothing on the pushed stream carries it: this polls the same route the
  // page does, a person's read that marks nothing. (The dialog that hung here until 2026-09-19
  // relied on that same rule and is retired with the page's arrival.)
  // design §4.5a **team header** → *answered for you* count (§4.9b, TD-075): the rows' team and
  // time from the poll, counted here against the newest one this browser has seen with the Inbox's
  // *Answered for you* group open — the browser's own memory, as FYI's *new* mark is, so looking
  // changes nothing at the home. A mark, never a control. `null` is *not known* (the host agent is
  // down): the headers keep what they showed rather than claim nothing was answered.
  const ANSWERED_SEEN = "inboxansweredseenat";
  let answeredMarks = null;
  AO.answeredCounts = function (marks, seen) {
    const n = {};
    (marks || []).forEach((m) => {
      const at = m.at || "";
      if (!seen || at > seen) n[m.team || ""] = (n[m.team || ""] || 0) + 1;
    });
    return n;
  };
  function syncAnsweredMarks() {
    if (!answeredMarks) return;
    const n = AO.answeredCounts(answeredMarks, store.get(ANSWERED_SEEN, ""));
    $$("[data-answered-team]").forEach((el) => {
      const k = n[el.dataset.answeredTeam] || 0;
      el.textContent = k ? `${k} answered for you` : "";
      el.classList.toggle("hidden", !k);
    });
  }
  let overdueN = null;  // the Needs you board items past their date, from the last poll (TD-178)
  // `full`: the Inbox's own pages, which redraw their rows from the read; every other page asks for
  // the counts alone (TD-611), never the megabytes of rows it would throw away
  // The counts' `rev` this page last drew (§4.4 *The Inbox's counts*, TD-616): a counts read sends it
  // as `since`, and one the server still holds answers `{unchanged: true}` with nothing to redraw.
  let countsRev = null;
  AO.refreshInboxCount = async function (full) {
    let got;
    try {
      // a visible page says so (§4.10 *Told on Telegram*, *Looking*): a row on a screen is not told
      const q = [
        full ? "" : "counts=1", !full && countsRev !== null ? `since=${countsRev}` : "",
        document.visibilityState === "visible" ? "watching=1" : "",
        full && AO.pressNow() ? `press=${AO.pressNow()}` : "",  // the pressing page's re-read alone waits (TD-3262)
      ].filter(Boolean);
      const r = await fetch("/api/person/inbox" + (q.length ? `?${q.join("&")}` : ""));
      if (!r.ok) return null;
      got = await r.json();
    } catch (e) { return null; }
    if (got.unchanged) return got;
    return AO.drawCounts(got);
  };
  // A tab's number: shown only above zero (§4.5a *the bar's three groups*)
  AO.drawTabCount = function (el, n) {
    if (!el) return;
    el.textContent = n > 0 ? String(n) : ""; el.classList.toggle("hidden", !(n > 0));
  };
  // The top bar's numbers, from a read or from the stream's `counts` (TD-616): one drawing for both.
  AO.drawCounts = function (got) {
    // a count with the host agent down holds no revision: the next read must not be `unchanged`
    countsRev = typeof got.rev === "number" && !got.agent_down ? got.rev : null;
    // `needs: null` is *not known* — the host agent is down — and a chip that read 0 would be a
    // lie in the one place a person looks to see whether anything is waiting (TD-069).
    // Two numbers, one per tab (§4.5a *the bar's three groups*, TD-932): the Queue's is the needs-you rows its
    // cards draw (`queue_n`), the Inbox's the rest — they add up to `needs`, what waits on a person
    if (got.needs !== null && got.needs !== undefined) {
      const q = typeof got.queue_n === "number" ? got.queue_n : 0;
      AO.drawTabCount($("#personneeds"), (got.needs || 0) - q);
      AO.drawTabCount($("#queueneeds"), q);
    }
    if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") document.dispatchEvent(new CustomEvent("ao:counts", { detail: got }));
    // §4.10 *The Inbox is a queue* (TD-079 step 2): FYI's own quiet number, *Inbox 1 · 5*, never
    // added to the first. `null` is *not known* here too — a chip reading 0 with the host agent
    // down would be the same lie the first one refuses to tell.
    const fyi = $("#personfyi"), m = got.fyi_n || 0;
    if (fyi && got.fyi_n !== null && got.fyi_n !== undefined) { fyi.textContent = m ? `· ${m}` : ""; fyi.classList.toggle("hidden", !m); }
    if (Array.isArray(got.answered_marks)) { answeredMarks = got.answered_marks; syncAnsweredMarks(); }
    // the Org rollup's *m overdue* (TD-178): `null` is not known, and the rollup keeps what it showed
    // — the rollup's line alone: every summary's pass is the swaps' (TD-3197)
    if (typeof got.overdue_n === "number") { overdueN = got.overdue_n; if (typeof syncRollup === "function") syncRollup(); }
    if (got.build_chip) { drawBuildChip(got.build_chip); fitUsage(); }
    return got;
  };
  // A page whose `/events` stream is up draws the counts it pushes and polls nothing (§4.4, TD-616);
  // the poll below runs only while no stream is — a page with none, or one that dropped.
  let streamsUp = 0;
  // §4.5a top bar **build** chip (TD-539): *live <MM-DD HH:MM>* in the browser's zone — the year in
  // front only when it is not this one — from `data-at`, then `data-rest`. Drawn at load and again
  // from each Inbox poll's `build_chip`, so a merge shows without a reload. *main +n* is a link to
  // the Inbox's promote row (`data-link`, `data-href`, TD-581): the chip's one pressable part.
  function buildStamp(at) {
    const d = new Date(Date.parse(at || ""));
    if (isNaN(d)) return "";
    const p = (n) => String(n).padStart(2, "0");
    const md = `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    return d.getFullYear() === new Date().getFullYear() ? md : `${d.getFullYear()}-${md}`;
  }
  // On a phone the time is left out where `data-rest` says anything (*main +14*, *held*), and the `title` keeps it (TD-3167).
  let buildTitle = null;
  function drawBuildChip(c) {
    const el = $("#buildchip");
    if (!el) return;
    if (c || buildTitle === null) buildTitle = (c ? c.title : el.title) || "";
    if (c) {
      el.className = `mono ${c.cls || ""}`; el.title = c.title || "";
      if (c.at) { el.dataset.at = c.at; el.dataset.rest = c.rest || ""; } else { delete el.dataset.at; delete el.dataset.rest; }
      if (c.href && c.link) { el.dataset.href = c.href; el.dataset.link = c.link; } else { delete el.dataset.href; delete el.dataset.link; }
    }
    const when = el.dataset.at ? buildStamp(el.dataset.at) : "";
    // at load with no `data-at` the server's own rendering stands
    const whole = when ? `live ${when}${el.dataset.rest || ""}` : c ? c.text || "" : null;
    if (whole === null) return;
    const short = !!when && !!el.dataset.rest && phoneBar();
    const full = short ? el.dataset.rest.replace(/^ · /, "") : whole;
    el.title = short ? `${whole}\n${buildTitle}` : buildTitle;
    const link = el.dataset.link, href = el.dataset.href;
    if (link && href && full.endsWith(link)) {
      el.textContent = full.slice(0, -link.length);
      const a = document.createElement("a");
      a.href = href; a.textContent = link; a.title = "the Inbox's promote row";
      el.appendChild(a);
    } else el.textContent = full;
  }
  drawBuildChip(null);
  if ($("#personneeds")) {
    // the Sessions page and the Inbox page render the count server-side; every other page reads it at
    // load. On the Inbox page the poll is the page's own, which refreshes the rows as well.
    // The Org reads it at load too: its number is server-rendered, but the team headers' *answered
    // for you* marks are counted in the browser (§4.9b) and would otherwise wait a whole poll.
    if (location.pathname !== "/inbox") AO.refreshInboxCount();
    // …and on a Queue's or a card's page it is an unasked read (`AO.pollInboxPage`, TD-3482)
    setInterval(() => {
      if (AO.pollInboxPage) AO.pollInboxPage(); else if (AO.refreshInboxPage) AO.refreshInboxPage(); else if (!streamsUp) AO.refreshInboxCount();
    }, 20000);
  }
  // a page drawn before the UI's first build of its rows says they are still loading (§4.4 *The rows a page draws*,
  // TD-3217): read again every two seconds while it says so, whatever stream the page has
  setInterval(() => {
    if (document.hidden || !$("[data-rows-loading]")) return;
    if (AO.refreshInboxPage) AO.refreshInboxPage(); else location.reload();
  }, 2000);

  $("#theme") && $("#theme").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme;
    store.set("theme", cur === "dark" ? "light" : "dark"); applyTheme();
  });
  $("#shellbtn") && $("#shellbtn").addEventListener("click", () => {
    const menu = $("#newmenu"); if (menu) menu.open = false;  // the + New ▾ menu folds on its choice
    const d = prompt("Shell in which directory?", store.get("lastdir", "~"));
    if (!d) return; store.set("lastdir", d);
    const f = $("#shellform"); f.querySelector("[name=dir]").value = d; f.submit();
  });

  // ---- countdowns and ages tick locally; transitions arrive as deltas, never from the clock ----
  function fmtAge(iso) {
    if (!iso) return "";
    const s = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000));
    if (s < 60) return s + "s"; if (s < 3600) return Math.floor(s / 60) + "m";
    if (s < 86400) return Math.floor(s / 3600) + "h " + Math.floor((s % 3600) / 60) + "m"; return Math.floor(s / 86400) + "d";
  }
  // The Doing list's short age (§4.5a **Ages and columns**, TD-232), in the very words `_short_age` in
  // `ui/common.py` draws: *0m* under a minute and ahead of the clock (TD-418), then one unit. "" = unreadable.
  // A stamp with no offset is UTC, as `_instant` reads it, never the browser's local time.
  function utcParse(iso) {
    const v = String(iso || "");
    return Date.parse(/T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(v) ? v + "Z" : v);
  }
  function fmtShortAge(iso) { return shortAgeAt(utcParse(iso), Date.now()); }
  function shortAgeAt(t, now) {
    if (isNaN(t)) return "";
    const s = Math.floor((now - t) / 1000);
    if (s < 60) return "0m"; if (s < 3600) return Math.floor(s / 60) + "m";
    if (s < 86400) return Math.floor(s / 3600) + "h"; return Math.floor(s / 86400) + "d";
  }
  AO.fmtShortAge = fmtShortAge;  // for the node probe (tests/test_ui_team_summary.py)
  // Once a minute, the shape's own grain, and at once for rows just put on the page: the age from the
  // row's timestamp and the exact time in the reader's clock as its tooltip — never `.age[data-since]`,
  // whose one-second tick would write *45s* over it. A cell that cannot be read stays empty.
  // One pass, each row's work once (TD-3197): the stamp parsed once, one clock read and one formatter for the
  // pass — `toLocaleString` builds a formatter per call — and a cell written only where its words changed.
  let localStamp = null;
  function showDoingAges(root) {
    const now = Date.now();
    localStamp = localStamp || new Intl.DateTimeFormat(undefined, { year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
    $$("[data-doing-at]", root || document).forEach((el) => {
      const iso = el.dataset.doingAt, t = iso ? utcParse(iso) : NaN;
      const age = isNaN(t) ? "" : shortAgeAt(t, now), title = isNaN(t) ? null : localStamp.format(t);
      if (el.textContent !== age) el.textContent = age;
      if (title !== null && el.title !== title) el.title = title;
    });
  }
  AO.showDoingAges = showDoingAges;
  setInterval(() => showDoingAges(), 60000);
  // A time left, in the very words `_left` in `ui/app.py` renders it into the row (§4.5 screen 6
  // *Layout*, TD-082): the server draws the number, this only keeps it moving, and because both
  // spell it the same way nothing on the row jumps when the first tick lands. "" = already past.
  function fmtLeft(iso) {
    const s = Math.floor((Date.parse(iso) - Date.now()) / 1000);
    if (!(s > 0)) return "";
    if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
    return `${Math.floor(s / 86400)}d`;
  }
  // a taken-over member's hover (§4.5 *A taken-over member is marked*, TD-1568): the lead, the age from its
  // stamp, the tail — the server's first title, rewritten on each tick as the card's clock is
  function takenTitles(root) {
    $$("[data-taken-lead]", root || document).forEach((el) => {
      const at = el.dataset.takenAt;
      el.title = [el.dataset.takenLead, at ? `${fmtAge(at)} ago` : "", el.dataset.takenTail].filter(Boolean).join(" ");
    });
  }
  AO.takenTitles = takenTitles;
  setInterval(() => {
    $$(".age[data-since]").forEach((el) => (el.textContent = fmtAge(el.dataset.since)));
    takenTitles();
    $$(".countdown[data-deadline]").forEach((el) => {
      if (!el.dataset.deadline) return;
      const left = fmtLeft(el.dataset.deadline);
      el.textContent = left ? `via hook · ${left} left` : "via hook · falling through to the terminal";
    });
    // design §4.5a **Inbox row: `steer`**: the time left, ticking here — the lapse itself is the
    // home's, and arrives as a changed entry on the next poll, never from this clock.
    $$(".timeleft[data-deadline]").forEach((el) => {
      if (!el.dataset.deadline) return;
      const left = fmtLeft(el.dataset.deadline);
      // an orphaned `steer` (§4.5a *Inbox row: orphaned question*, TD-2861): its default stands at the
      // bound, and `then` says what its asker's team does with that
      const then = el.dataset.then;
      if (then) el.textContent = left ? `${left} left, ${then}` : `the time is up: ${then.replace(/^then /, "")}`;
      else el.textContent = left ? `${left} left — then it goes with its default` : "the time is up: the sender goes with its default";
    });
    // a time left inside a sentence, its lead in front of it (*: its reason ends in 12m 03s*), gone once past: never a
    // steer's words above (§4.5 *Responsiveness* rule 4, TD-3364)
    $$(".endsin[data-deadline]").forEach((el) => {
      const left = fmtLeft(el.dataset.deadline);
      el.textContent = left ? `${el.dataset.lead || ""}${left}` : "";
    });
    showLocalTimes();
  }, 1000);

  // A stored instant (UTC) shown in the browser's own clock: a person who snoozed until *tomorrow
  // 08:00* must read back tomorrow 08:00, not the UTC instant behind it — which stays on the
  // element's title. It does not change once written, so each element is written once; the callers
  // are the tick above and whatever has just put new rows on the page.
  function showLocalTimes() {
    $$(".localtime[data-at]").forEach((el) => {
      if (el.dataset.shown === "1") return;
      const d = new Date(Date.parse(el.dataset.at || ""));
      el.textContent = isNaN(d) ? el.dataset.at || "" : d.toLocaleString();
      el.dataset.shown = "1";
    });
  }

  // ---- events websocket with backoff; a reconnect reloads the snapshot once, never in a loop ----
  // design §4.5 *A reconnect reloads once, never in a loop* (TD-692, TD-694). The page reloads when its
  // stream comes back after a close, and records each such reload's time in `sessionStorage` under
  // `ao.reloads:<path>`; three in the last 60 s hold the fourth back and draw the reload-loop banner.
  // `ao.reloading:<path>` marks a reload the page made itself, so a load that finds it keeps the
  // times and any other load (F5, a link, **Reload**) clears them. Storage that throws counts nothing.
  AO.RELOADS_MAX = 3; AO.RELOADS_WINDOW = 60000;
  const reloadsKey = () => `ao.reloads:${location.pathname}`, reloadingKey = () => `ao.reloading:${location.pathname}`;
  try {
    if (sessionStorage.getItem(reloadingKey()) !== null) sessionStorage.removeItem(reloadingKey());
    else sessionStorage.removeItem(reloadsKey());
  } catch (e) { /* storage that throws counts nothing */ }
  let reloadLoopDrawn = false;
  function drawReloadLoop() {
    if (reloadLoopDrawn) return;
    reloadLoopDrawn = true;
    const b = $("#reloadloop"); if (b) b.hidden = false;
  }
  // §4.5a *every page: reload-loop banner* **Reload**: clears the count, then a load of the person's own
  const reloadBtn = $("#reloadloopbtn");
  if (reloadBtn) reloadBtn.addEventListener("click", () => {
    try { sessionStorage.removeItem(reloadsKey()); sessionStorage.removeItem(reloadingKey()); } catch (e) {}
    location.reload();
  });
  // A stream came back after a close: reload, unless three reloads in the window hold this one back.
  // Returns whether it reloaded. `location.reload()` does not stop the page at once, so the messages
  // still arriving before it goes are the same reload, counted once.
  let reloadMade = false;
  function reloadOnReturn() {
    if (reloadMade) return true;
    let times;
    try {
      times = JSON.parse(sessionStorage.getItem(reloadsKey()) || "[]");
      if (!Array.isArray(times)) times = [];
    } catch (e) { reloadMade = true; location.reload(); return true; }
    const now = Date.now();
    times = times.filter((t) => typeof t === "number" && now - t < AO.RELOADS_WINDOW && t <= now);
    if (times.length >= AO.RELOADS_MAX) {
      try { sessionStorage.setItem(reloadsKey(), JSON.stringify(times)); } catch (e) {}
      drawReloadLoop();
      return false;
    }
    try {
      times.push(now);
      sessionStorage.setItem(reloadsKey(), JSON.stringify(times));
      sessionStorage.setItem(reloadingKey(), "1");
    } catch (e) {}
    reloadMade = true;
    location.reload();
    return true;
  }
  // the `v=` of the `app.js` link this page loaded: the stream says it as `page=`, so the UI's
  // open-rate warning names the build the page came from beside the one it serves
  const pageHash = (() => {
    try { return new URL(document.currentScript.src, location.href).searchParams.get("v") || ""; } catch (e) { return ""; }
  })();
  let errorToasted = false;  // an `error` event is toasted once per page load
  // `query` asks for a light stream (TD-572): `light=1` on the Focus and Inbox pages, the Queue and a
  // card's page (TD-3329), which draw no cards and no team groups, and hear of another record only when it moves (its state, team or
  // controllers); `focus=<id>` keeps that one record's deltas whole.
  function connectEvents(onEvent, query) {
    let delay = 500, reconnected = false, leaving = false;
    window.addEventListener("pagehide", () => { leaving = true; });
    window.addEventListener("pageshow", () => { leaving = false; });
    // the one thing the page says on its stream: whether it is visible, which the counts keeper
    // hands the home as Looking (§4.10 *Told on Telegram*, TD-616)
    let sock = null, up = false, retry = null;
    const say = () => { if (sock && sock.readyState === 1) sock.send(JSON.stringify({ visible: document.visibilityState === "visible" })); };
    document.addEventListener("visibilitychange", say);
    const params = new URLSearchParams(query || "");
    params.set("page", pageHash); params.set("at", location.pathname);
    function open() {
      const ws = sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/events?${params}`);
      // The handshake succeeds even when the agent is down (the server accepts, then closes), so
      // "up" is the first message that is not `error`, never onopen — and the backoff is put back
      // there too, or an accepted-then-closed socket reopens every half second.
      ws.onopen = () => { say(); };
      ws.onmessage = (m) => { const ev = JSON.parse(m.data);
        // `error` is not up: toasted once, and the stream stays as it was — no banner cleared, no
        // count, no reload, *reconnected* kept — so a stream that fails at each open never reloads
        if (ev.event === "error") { if (!errorToasted) { errorToasted = true; AO.toast(ev.text); } return; }
        delay = 500;
        setDown(false);
        if (reconnected) {
          if (reloadOnReturn()) return;
          reconnected = false;  // held back: this stream is the page's own from here on
        }
        if (!up) AO.startsAsk();  // the starts already under way, which no `op` event here told (TD-3523)
        if (!up) { up = true; streamsUp++; }
        if (ev.event === "op") { AO.opHeard(ev.op); return; }  // a press's operation moved (TD-3193)
        if (ev.event === "usage") onUsage(ev); else if (ev.event === "counts") AO.drawCounts(ev); else onEvent(ev);
      };
      // a close the page caused by leaving is no outage (TD-372); the reconnect stays, so a page
      // restored from the back-forward cache reconnects and reloads as after any other close
      ws.onclose = () => { if (!leaving) setDown(true); if (up) { up = false; streamsUp--; } reconnected = true; retry = setTimeout(open, delay); delay = Math.min(delay * 2, 10000); };
      ws.onerror = () => ws.close();
    }
    open();
    // iOS drops the stream whenever it suspends the page (§4.5 *On the home screen*, TD-1299): back in view, or back
    // online, a closed stream dials at once rather than wait out its backoff
    const revive = () => {
      if (document.visibilityState === "hidden" || !sock || sock.readyState !== 3) return;
      clearTimeout(retry); retry = null; delay = 500; open();
    };
    document.addEventListener("visibilitychange", revive);
    window.addEventListener("online", revive);
  }
  AO.connectEvents = connectEvents;  // node's probes (tests) drive it with a fake socket
  // A `rows` event's test (§4.5 *Two revisions*, TD-3262): whether the revision `key` names (`rev` or `inbox`) moved
  // since the last event this page heard — never on the first, which says what the page drew from, unless the page
  // drew its own revision (`from`): then the first moves it where the revision passed it before the stream joined
  AO.rowsMoved = (key, from) => {
    let held = typeof from === "number" && Number.isFinite(from) ? from : null;
    return (ev) => {
      if (!ev || ev.event !== "rows" || typeof ev[key] !== "number") return false;
      const moved = held !== null && ev[key] !== held;
      held = ev[key];
      return moved;
    };
  };
  // ---- usage chip: one span per account, its **worst** window, the rest on hover (TD-001, TD-073, TD-122) ----
  // The windows and their labels are the adapter's — this file names no window of any one tool, so a
  // tool with one daily window or three windows prints what it has. The server regroups each pushed
  // profile reading into its account (`usage_accounts`) and sends `{account, usage}`; `usage: null`
  // means no live session's profile names that account any more: its chip goes.
  const NEAR_CAP = 80;  // "at or near a cap": never collapsed into +n, whatever the room (Paul 2026-09-19)
  // Why the last poll gave no reading: the adapter's `reason` word in words (§4.2, TD-087). Keyed on
  // the word, never on text; a word this table does not know is printed as itself.
  const USAGE_WHY = {
    rate_limited: "rate-limited by the usage endpoint", no_credentials: "no credentials for this profile",
    no_profile: "no such profile", error: "the usage endpoint could not be read",
  };
  // One account's chip, or null for none — `usage_chip` in app.py is the same rule for the server's
  // render, and the tests hold the two to the same cases. **The age** (§4.5a, TD-233 slice 1): past
  // five minutes the reading's age follows the number, past `USAGE_FRESH` the chip is dimmed, past
  // `USAGE_UNKNOWN` or the worst window's reset it reads *unknown since 22:21 (was 88%)*; the hover
  // says when it was read, from where, and why the poll since failed. A refusal with nothing ever
  // held is `<profile>: no reading yet`. An `ok` with no windows is a tool that reports no quota: no chip.
  // This window's row of the gate's reading (§6, TD-100), where the profile's reserve makes a line.
  function usageLine(w, lines) {
    const row = (Array.isArray(lines) ? lines : []).find((r) => r && typeof r === "object" && r.label === w.label);
    return row && typeof row.line === "number" ? row : null;
  }
  // The projection the gate reads for a window (§6, TD-233): the row's `pct` when it is `projected`.
  const projectedOf = (row) => (row && row.projected && typeof row.projected === "object" && !Array.isArray(row.projected) && typeof row.pct === "number" ? row.pct : null);
  function usageHover(w, row) {
    if (!row) return `${w.label} ${w.pct}% (resets ${w.resets || "?"})`;
    const pr = projectedOf(row);
    return `${w.label} ${w.pct}%${pr !== null ? `, projected ${pr}%` : ""} / line ${row.line}% (${reserveWhy(row)}; resets ${w.resets || "?"})`;
  }
  // A line's reserve, the days left a per-day reserve counts, and when the line next moves — the
  // account's one line (TD-100, TD-1610).
  function reserveWhy(row) {
    const r = row.reserve, ln = row.line;
    let why;
    if (r && typeof r === "object" && Number.isInteger(r.per_day) && r.per_day > 0) {
      why = `reserve ${r.per_day}% a day`;
      if (ln > 0) why += `, ${Math.floor((100 - ln) / r.per_day)} days left`;
    } else why = r == null ? "reserve ?" : `reserve ${r}%`;
    return `${why}; line moves ${row.next || "?"}`;
  }
  // The profiles sharing the account, each with its live sessions, for the hover (TD-122): the reserve and
  // its line are the account's (TD-1610), on the window rows above — `_usage_profiles` in common.py.
  function usageProfiles(u) {
    const parts = [];
    for (const p of Array.isArray(u.profiles) ? u.profiles : []) {
      if (!p || typeof p !== "object") continue;
      const names = (Array.isArray(p.sessions) ? p.sessions : []).map(String);
      parts.push(names.length ? `${String(p.name)}: ${names.join(", ")}` : String(p.name));
    }
    return parts.length ? `profiles on this account:\n${parts.join("\n")}` : "";  // one per line (TD-270)
  }
  // A token count as the server says it (`tokens_short`): `231k`, `1.2M`, `2.1B`; under a thousand, as it is;
  // a unit promotes where its rounding reaches the next (999,500 is `1M`, never `1000k`).
  // Half to even, as Python's `round` and format are, so a tie reads the same in both homes.
  const halfEven = (x) => { const f = Math.floor(x), d = x - f; return d > 0.5 || (d === 0.5 && f % 2 !== 0) ? f + 1 : f; };
  const tokShort = (n) => {
    if (n < 1e3) return String(n);
    const k = halfEven(n / 1e3), m = halfEven(n / 1e5);
    return k < 1e3 ? `${k}k` : m < 1e4 ? String(m / 10) + "M" : String(halfEven(n / 1e8) / 10) + "B";
  };
  const money = (v) => "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace(/\.00$/, "");
  // A metered profile's amount for a window as the chip writes it — `_amount_says` in common.py.
  function amountSays(a) {
    if (!a || typeof a !== "object" || typeof a.value !== "number" || !Number.isFinite(a.value)) return "";
    return a.unit === "$" ? money(a.value) : `${tokShort(Math.trunc(a.value))} tok`;
  }
  const METERED_KINDS = [["input", "in"], ["output", "out"], ["cache_read", "cache read"], ["cache_write", "cache write"]];
  // A **metered** account's chip (§4.5a **usage**, TD-151 slice 5) — `_metered_chip` in app.py is
  // the same rule: the account's spend over the window's amount, worst the one nearest its amount,
  // amber from eight tenths, red at it; *spend unknown* when the adapter could not read; never stale.
  // A window's turns and pace on the hover (TD-151) — `_pace_says` in app.py is the same rule.
  function paceSays(w, now) {
    let out = "";
    if (Number.isInteger(w.turns)) out += ` · ${w.turns.toLocaleString("en-US")} turn${w.turns === 1 ? "" : "s"}`;
    const p = w.pace && typeof w.pace === "object" ? w.pace : null;
    if (!p || typeof p.per_hour !== "number" || !Number.isFinite(p.per_hour) || !["$", "tok"].includes(p.unit)) return out;
    out += ` · ${p.unit === "$" ? money(p.per_hour) : `${tokShort(Math.trunc(p.per_hour))} tok`}/h`;
    const at = instant(p.at), amount = amountSays(w.amount);
    if (at !== null && amount) {
      const d = new Date(at), pad = (n) => String(n).padStart(2, "0"), hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
      const today = d.toDateString() === new Date(now).toDateString();
      out += ` · at this pace ${amount} by ${today ? hm : `${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getDay()]} ${hm}`}`;
    }
    return out;
  }
  function meteredChip(profile, u, windows, now) {
    now = typeof now === "number" ? now : Date.now();
    const isNum = (v) => typeof v === "number" && Number.isFinite(v);
    const spend = (w) => {
      const s = w.spent, a = w.amount && typeof w.amount === "object" ? w.amount : {};
      return a.unit === "tok" || !isNum(s.cost) ? `${tokShort(Math.trunc(s.total || 0))} tok` : money(s.cost);
    };
    const amount = (w) => amountSays(w.amount);
    const pct = (w) => Number.isInteger(w.pct) ? w.pct : null;
    let worst = windows[0];
    for (const w of windows) if (pct(w) !== null && (pct(worst) === null || pct(w) > pct(worst))) worst = w;
    const n = pct(worst) || 0;
    let text = `${profile} · ${worst.label} ${spend(worst)}`;
    if (amount(worst)) text += ` / ${amount(worst)}`;
    let title = windows.map((w) => {
      const t = w.spent.tokens && typeof w.spent.tokens === "object" ? w.spent.tokens : {};
      const kinds = METERED_KINDS.map(([k, word]) => `${tokShort(Math.trunc(t[k] || 0))} ${word}`).join(", ");
      let part = `${w.label} ${spend(w)}`;
      if (amount(w)) part += ` / ${amount(w)} (${pct(w) !== null ? pct(w) : "?"}%)`;
      part += paceSays(w, now);
      return `${part} — ${kinds} (resets ${w.resets || "?"})`;
    }).join("\n");  // one window per line (TD-270)
    const reason = String(u.reason || "ok");
    if (reason !== "ok") { text += " · spend unknown"; title = `spend unknown: ${USAGE_WHY[reason] || reason}\n${title}`; }
    const sharing = usageProfiles(u);
    if (sharing) title += `\n\n${sharing}`;
    const near = n >= NEAR_CAP;
    const num = spend(worst), line = amount(worst);
    return { text, title, pct: n, cls: n >= 100 ? "cap" : near ? "near" : "", near, num, short: line ? `${num} / ${line}` : num, gap: line && pct(worst) !== null ? 100 - n : null };
  }
  // How old a reading may be before the chip says so (§4.5a *The age*, TD-233 slice 1), in seconds:
  // `USAGE_AGED` and the rest in app.py are the same three numbers.
  const NO_NUMBER = { num: "usage ?", short: "usage ?", gap: null };  // a phone's chip with no number to offer (TD-3167)
  const USAGE_AGED = 5 * 60, USAGE_FRESH = 15 * 60, USAGE_UNKNOWN = 3 * 3600;
  const USAGE_SOURCE = { asked: "asked of the endpoint", reported: "reported by a session" };
  // An instant off a record, or null for what `_instant` would not read: an ISO date, a naive one UTC.
  function instant(iso) {
    if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(iso)) return null;
    let s = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? iso + "T00:00:00" : iso;
    if (!/(Z|[+-]\d{2}:?\d{2})$/.test(s)) s += "Z";
    const t = Date.parse(s);
    return Number.isNaN(t) ? null : t;
  }
  const usageAge = (secs) => { secs = Math.max(0, Math.floor(secs)); return secs < 3600 ? `${Math.floor(secs / 60)}m` : secs < 86400 ? `${Math.floor(secs / 3600)}h` : `${Math.floor(secs / 86400)}d`; };
  function usageClock(t, now) {
    const d = new Date(t), pad = (n) => String(n).padStart(2, "0");
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return now - t >= 86400e3 ? `${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getDay()]} ${hm}` : hm;
  }
  AO.tokShort = tokShort;  // read by tests/test_models.py's edge cases, held to `tokens_short`
  AO.usageChip = function (profile, u, now) {
    if (!u || typeof u !== "object") return null;
    const spent = (Array.isArray(u.windows) ? u.windows : []).filter((w) => w && typeof w === "object" && w.spent && typeof w.spent === "object" && !Array.isArray(w.spent));
    if (spent.length) return meteredChip(profile, u, spent, now);
    const windows = (Array.isArray(u.windows) ? u.windows : []).filter((w) => w && typeof w.pct === "number");
    const reason = String(u.reason || "ok"), refused = reason !== "ok";
    if (!windows.length && !refused) return null;
    let why = "";
    if (refused) {
      why = "the last poll was refused: " + (USAGE_WHY[reason] || reason);
      if (typeof u.retry_after === "number") why += `, which asked to be left ${Math.max(1, Math.ceil(u.retry_after / 60))} min`;
    }
    const sharing = usageProfiles(u);
    if (!windows.length) return { text: `${profile}: no reading yet`, title: `no usage reading for ${profile} yet — ${why}` + (sharing ? `\n\n${sharing}` : ""), pct: 0, cls: "unknown", near: false, ...NO_NUMBER };
    now = typeof now === "number" ? now : Date.now();
    const at = instant(u.fetched), secs = at === null ? null : Math.max(0, (now - at) / 1000);
    const read = at === null ? null : { secs, age: usageAge(secs), clock: usageClock(at, now), source: USAGE_SOURCE[String(u.source || "asked")] || String(u.source) };
    // a window past its reset is unknown until read again — never zero, never a cap (§4.4)
    const gone = new Set(windows.filter((w) => { const r = instant(w.resets); return r !== null && r <= now; }));
    // worst = the smallest gap to its line, the tool's 100% where the profile has no reserve (§4.5a, TD-100)
    // the number the gate reads: the projection while it projects (§6, TD-233), else the reading
    const shown = ([w, r]) => { const pr = projectedOf(r); return pr === null ? w.pct : pr; };
    const gap = (x) => (x[1] ? x[1].line : 100) - shown(x);
    const ws = windows.map((w) => [w, usageLine(w, u.lines)]).sort((a, b) => (gone.has(a[0]) - gone.has(b[0])) || gap(a) - gap(b) || shown(b) - shown(a));
    const [worst, row] = ws[0];
    const projected = gone.has(worst) ? null : projectedOf(row);
    const parts = ws.map(([w, r]) => gone.has(w) ? `${w.label} unknown since its reset at ${usageClock(instant(w.resets), now)} (was ${w.pct}%)` : usageHover(w, r));
    // the reading, why it is held, then each window on its own line; a blank line; the profiles (TD-270)
    let title = [...(read ? [`read at ${read.clock}, ${read.age} ago, ${read.source}`] : []), ...(why ? [why] : []), ...parts].join("\n");
    if (sharing) title += `\n\n${sharing}`;
    if (gone.has(worst) || (projected === null && read && read.secs > USAGE_UNKNOWN)) {
      // the number is no longer offered as the account's (§4.5a *The age*); it stays on the hover
      const since = gone.has(worst) ? instant(worst.resets) : at;
      return { text: `${profile} · ${worst.label} unknown since ${usageClock(since, now)} (was ${worst.pct}%)`, title, pct: 0, cls: "unknown", near: false, ...NO_NUMBER };
    }
    const n = shown([worst, row]);
    const near = n >= 100 || (row ? n >= row.line - 10 : n >= NEAR_CAP);
    let cls = n >= 100 ? "cap" : near ? "near" : "";
    let text = `${profile} · ${worst.label} ${worst.pct}%`;  // *Claude · paul · week 24%* (TD-122)
    if (row && projected === null) text += ` / ${row.line}%`;  // *grind · week 61% / 70%* (TD-100)
    if (read && read.secs > USAGE_AGED) text += ` · ${read.age}`;  // *Claude · paul · week 88% · 6h* (TD-230)
    if (row && projected !== null) text += ` · projected ${projected}% / ${row.line}%`;  // *week 88% · 2h · projected 96% / 95%* (TD-233)
    if (read && read.secs > USAGE_FRESH) cls = (cls + " old").trim();  // still red at a cap
    return { text, title, pct: n, cls, near, num: `${n}%`, short: row ? `${n}% / ${row.line}%` : `${n}%`, gap: (row ? row.line : 100) - n };
  };
  function onUsage(ev) {
    const chip = $("#usagechip"); if (!chip) return;
    let el = chip.querySelector(`[data-account="${CSS.escape(ev.account)}"]`);
    const c = AO.usageChip(ev.account, ev.usage);
    // The chip and the space after it were added together, so they go together: an account that
    // comes and goes all day would otherwise leave a text node behind each time, and those widths
    // are what `fitUsage` measures against (review of PR #279).
    if (!c) { if (el) { const sep = el.nextSibling; if (sep && sep.nodeType === 3) sep.remove(); el.remove(); } fitUsage(); return; }
    if (!el) { el = document.createElement("span"); el.dataset.account = ev.account; chip.insertBefore(el, $("#usagemore")); chip.insertBefore(document.createTextNode(" "), $("#usagemore")); }
    el.dataset.usage = JSON.stringify(ev.usage);
    drawUsage(el, c);
    fitUsage();
    if (AO.focusUsage) AO.focusUsage();  // a Focus keeps it for its disconnect card (TD-923)
  }
  function drawUsage(el, c) {
    el.dataset.pct = c.pct;
    el.dataset.near = c.near ? "1" : "";
    el.dataset.gap = c.gap === null ? "" : c.gap; el.dataset.short = c.short; el.dataset.num = c.num;
    el.textContent = c.text;
    el.className = c.cls;
    el.title = c.title;
    wholeUsage.set(el, { text: c.text, title: c.title });
  }
  // each account's whole reading, which a phone's one number stands for and its `title` keeps
  const wholeUsage = new WeakMap();
  // A reading ages with no event to say so — the endpoint refusing is exactly when none comes — so
  // each chip is drawn again once a minute from the reading it holds (`data-usage`, TD-233 slice 1).
  function ageUsage() {
    const chip = $("#usagechip"); if (!chip) return;
    for (const el of chip.querySelectorAll("[data-usage]")) {
      let u; try { u = JSON.parse(el.dataset.usage); } catch (e) { continue; }
      const c = AO.usageChip(el.dataset.account, u);
      if (c) drawUsage(el, c);
    }
    fitUsage();
  }
  setInterval(ageUsage, 60e3);
  // The one account a phone's chip draws (§4.5a **usage** *On a phone*, TD-3167), as an index into `list`, the chips in
  // the order they are drawn: one at or near a cap first, then the smallest gap to its line, then the higher number;
  // one with no number to offer (`gap` null) after every one that has one.
  AO.nearestAccount = function (list) {
    const none = (c) => (c.gap === null || c.gap === undefined ? 1 : 0);
    const before = (a, b) => none(a) - none(b) || (b.near ? 1 : 0) - (a.near ? 1 : 0) || (none(a) ? 0 : a.gap - b.gap || b.pct - a.pct);
    let best = list.length ? 0 : -1;
    list.forEach((c, i) => { if (before(c, list[best]) < 0) best = i; });
    return best;
  };
  // Whether the bar has a phone's shape (§4.5 *Widths*).
  function phoneBar() { return !!window.matchMedia && window.matchMedia("(max-width: 720px)").matches; }
  // What the readings draw in the room they have (§4.5a *the bar's three groups* **Widths**, **usage**; TD-3167).
  // Wider than a phone (TD-3187): chips side by side while they fit; past that the host's name goes, then all but the
  // worst accounts collapse into `+n`, which shows them on hover, never one at or near a cap in it; then the phone's
  // one number where the near accounts alone do not fit. A phone: the one number, and where the strip has
  // no room its line goes, then a `+n` that counts no near account, then the build chip's words are cut. No rotation: a
  // display that rotates hides the number at the moment it is looked at (TD-073, decided by Paul 2026-09-19).
  function fitUsage() {
    const chip = $("#usagechip"); if (!chip) return;
    const more = $("#usagemore"), strip = $("#readings"), spans = [...chip.querySelectorAll("[data-account]")];
    const whole = (s) => { if (!wholeUsage.has(s)) wholeUsage.set(s, { text: s.textContent, title: s.title }); return wholeUsage.get(s); };
    spans.forEach((s) => { const w = whole(s); s.classList.remove("hidden"); if (s.textContent !== w.text) s.textContent = w.text; s.title = w.title; });
    if (!more || !strip) return;
    strip.classList.remove("nohost"); strip.classList.remove("cut");
    const count = (hidden) => {
      const worst = hidden.some((s) => s.classList.contains("cap")) ? "cap" : hidden.some((s) => s.dataset.near) ? "near" : "";
      more.className = hidden.length ? worst : "hidden";
      more.textContent = hidden.length ? `+${hidden.length}` : "";
      more.title = hidden.map((s) => `${whole(s).text} — ${whole(s).title}`).join("\n\n");  // a chip's title is lines now: a blank line between chips (TD-270)
    };
    count([]);
    const fits = () => strip.scrollWidth <= strip.clientWidth + 1;
    if (!phoneBar()) {
      if (fits()) return;
      strip.classList.add("nohost");
      // Hide the least important first: lowest worst-window percentage, and never one at or near a cap
      // — near its line where a profile on the account has a reserve (TD-100), which is the chip's own `near`.
      const droppable = spans.filter((s) => !s.dataset.near).sort((a, b) => (+a.dataset.pct || 0) - (+b.dataset.pct || 0));
      const hidden = [];
      while (!fits() && droppable.length) { const s = droppable.shift(); s.classList.add("hidden"); hidden.push(s); count(hidden); }
      if (fits()) return;
    }
    const one = spans[AO.nearestAccount(spans.map((s) => ({ near: !!s.dataset.near, pct: +s.dataset.pct || 0, gap: s.dataset.gap ? +s.dataset.gap : null })))];
    if (one) {
      const rest = spans.filter((s) => s !== one);
      one.classList.remove("hidden"); rest.forEach((s) => s.classList.add("hidden"));
      one.textContent = one.dataset.short; one.title = `${whole(one).text}\n${whole(one).title}`;
      count(rest);
      if (!fits()) one.textContent = one.dataset.num;
      if (!fits() && !rest.some((s) => s.dataset.near)) {
        count([]);
        if (rest.length) one.title += `\n\n${rest.map((s) => `${whole(s).text} — ${whole(s).title}`).join("\n\n")}`;  // the +n's list, with nothing else to hold it
      }
    }
    if (!fits()) strip.classList.add("cut");
  }
  // The readings redrawn for the window they are in: a crossing of 720 px changes the build chip's words too.
  AO.fitBar = function () { drawBuildChip(null); fitUsage(); };
  // design §4.5 *The host agent's down banner* (TD-372): drawn only once the socket has stayed
  // down for `AO.DOWN_GRACE`, so a navigation or a promote's two-second restart draws nothing; any
  // message clears it at once. A close while one is already pending or shown keeps the first.
  AO.DOWN_GRACE = 3000;
  let downTimer = null, downShown = false;
  function drawDown(down) {
    downShown = down;
    const dot = $("#hostdot"); if (dot) dot.classList.toggle("down", down);
    const b = $("#agentdown"); if (b) b.classList.toggle("hidden", !down);
    const hd = $("#hostdown"); if (hd) hd.hidden = down;  // the views are the last kept: the down banner says why (TD-2972)
  }
  function setDown(down) {
    if (down) { if (!downTimer && !downShown) downTimer = setTimeout(() => { downTimer = null; drawDown(true); }, AO.DOWN_GRACE); return; }
    clearTimeout(downTimer); downTimer = null;
    drawDown(false);  // a banner the server rendered at load included
  }
  AO.setDown = setDown;
  // design §4.2 *`unreachable` is a host's* (TD-2972): one banner row per unreachable node, from the cards'
  // `data-down-*` (`cards.view`'s `down_host`), the same rows `common.host_down_rows` draws at load — host
  // name order, the volatile note, *since* in local time (`HH:MM` today, `MM-DD HH:MM` on another day, left
  // out with the word at none), the link's why, and the live records counted, the filter box aside.
  AO.downSince = function (iso, now) {
    const at = iso ? new Date(iso) : null; if (!at || isNaN(at)) return "";
    now = now || new Date();
    const p = (n) => String(n).padStart(2, "0"), hm = `${p(at.getHours())}:${p(at.getMinutes())}`;
    const today = at.getFullYear() === now.getFullYear() && at.getMonth() === now.getMonth() && at.getDate() === now.getDate();
    return today ? hm : `${p(at.getMonth() + 1)}-${p(at.getDate())} ${hm}`;
  };
  AO.hostDownRows = function (cards, now) {
    const hosts = {};
    cards.forEach((c) => {
      if (!c.downHost) return;
      const h = hosts[c.downHost] || (hosts[c.downHost] = { since: c.downSince || "", why: c.downWhy || "", n: 0, volatile: false });
      h.volatile = h.volatile || !!c.downVolatile;
      if (c.downLive) h.n += 1;
    });
    return Object.keys(hosts).sort().map((host) => {
      const h = hosts[host], when = AO.downSince(h.since, now);
      let rest = (h.volatile ? " (a volatile host: asleep?)" : "") + " unreachable";
      if (when) rest += ` since ${when}`;
      if (h.why) rest += ` — ${h.why}`;
      if (h.n) rest += ` · ${h.n} session${h.n === 1 ? "" : "s"}`;
      return { host, rest, n: h.n };
    });
  };
  AO.hostDownHtml = function (rows) {
    const e = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    return rows.map((r) => `<div class="warn" data-host="${e(r.host)}"><span>⚠ <b>${e(r.host)}</b>${e(r.rest)}</span></div>`).join("");
  };
  function drawHostDown() {
    const box = $("#hostdown"); if (!box) return;
    const html = AO.hostDownHtml(AO.hostDownRows($$("#groups .sc:not(.plus)").map((c) => c.dataset)));
    if (box.innerHTML !== html) box.innerHTML = html;
    box.hidden = downShown;
  }

  // ---- Org (design §4.5 screen 1) ----
  // The page is one or more `.tgroup` sections, each an optional header plus its own `.grid`: one
  // per team when any session carries a `team` badge or any team is defined (design §4.5a **team
  // groups**, §4.9), and one unnamed, headerless group otherwise. One order, no control (design
  // §4.5, 2026-09-18): inside a group the manager's card, then urgency, then name.
  const sections = () => $$("#groups .tgroup");
  function layout() {
    const box = $("#groups"); if (!box) return;
    sections().forEach((sec) => {
      const grid = $(".grid", sec), manager = sec.dataset.manager || "";
      // a team's + card (§4.5a *team card: + card*, TD-379) is no session: it is not sorted, and
      // placing every session from index 0 leaves it last
      const cards = $$(".sc:not(.plus)", grid);
      // `card_order` in cards.py: urgency, then an unseen session first (TD-1228), then an interactive
      // session ahead of an unattended one (TD-095)
      cards.sort((a, b) => (b.dataset.id === manager) - (a.dataset.id === manager) || (+a.dataset.rank - +b.dataset.rank)
        || (!!b.dataset.unseen - !!a.dataset.unseen) || (!!b.dataset.mine - !!a.dataset.mine)
        || a.dataset.name.localeCompare(b.dataset.name))
        .forEach((c, i) => AO.placeAt(grid, c, i));
    });
    applyFilter();
    const shown = $$("#groups .sc:not(.plus)").filter((c) => !c.hidden);
    // the Org's title line; the Repo page draws the cards without it (TD-740)
    if ($("#count")) $("#count").textContent = `${shown.length} session${shown.length === 1 ? "" : "s"}`;
    if ($("#empty")) $("#empty").hidden = shown.length > 0;
    const counts = {}; shown.forEach((c) => (counts[c.dataset.state] = (counts[c.dataset.state] || 0) + 1));
    if ($("#badges")) $("#badges").innerHTML = [["needs-you", "needs", "needs you"], ["limited", "limited", "limited"], ["stalled?", "stalled", "stalled"]]
      .filter(([k]) => counts[k]).map(([k, cls, l]) => `<span class="pill s-${cls}"><span class="dot"></span>${counts[k]} ${l}</span>`).join("");
    syncTeams();
    drawHostDown();
  }
  // The Org's filter box (§4.5a **filter…**, TD-418, built by TD-428): words, each one a test, and a
  // card is shown when it passes them all. `team:<name>` is the form the card's team badge writes: an
  // exact match on the badge, not a substring of the card's text, so a team whose name also appears
  // in a branch stays clean. `state:<word>` is the form the rollup's Agents pills write (TD-176): the
  // card's pill word, hyphenated — `needs-you`, `working`, `on-call`. `mine`, the whole word alone,
  // is the person's own — the interactive sessions — `unseen`, the whole word alone, the cards carrying
  // the unseen mark whatever their pill (TD-1228), and `kind:command` shows the command runs,
  // hidden without it (the two in place of the *mine* toggle and the *show command runs* box). Any
  // other word is text the card must contain.
  AO.orgWords = function (raw) {
    const w = { team: null, state: null, mine: false, unseen: false, command: false, text: [] };
    String(raw || "").trim().split(/\s+/).filter(Boolean).forEach((word) => {
      const low = word.toLowerCase();
      if (low.startsWith("team:")) w.team = low.slice(5);
      else if (low.startsWith("state:")) w.state = low.slice(6);
      else if (low === "mine") w.mine = true;
      else if (low === "unseen") w.unseen = true;
      else if (low === "kind:command") w.command = true;
      else w.text.push(low);
    });
    return w;
  };
  // A team badge or an Agents pill presses one word (`team:<name>`, `state:<word>`): it replaces a
  // word of the same prefix, or is added, and pressed again it is taken out — the box's other words
  // (`mine`, `kind:command`, text) stay as they were. A bare word (`unseen`) is added or taken out alone.
  AO.orgToggleWord = function (raw, word) {
    const prefix = word.slice(0, word.indexOf(":") + 1).toLowerCase(), low = word.toLowerCase();
    const words = String(raw || "").trim().split(/\s+/).filter(Boolean);
    const had = words.some((w) => w.toLowerCase() === low);
    const rest = words.filter((w) => (prefix ? !w.toLowerCase().startsWith(prefix) : w.toLowerCase() !== low));
    return (had ? rest : [...rest, word]).join(" ");
  };
  // `c` is what a card says of itself: its `data-*` (`kind`, `team`, `pill`, `mine`, `unseen`) and its text.
  AO.orgPasses = function (c, w) {
    if (c.kind === "command" && !w.command) return false;
    if (w.team !== null && (c.team || "").toLowerCase() !== w.team) return false;
    if (w.state !== null && (c.pill || "") !== w.state) return false;
    if (w.mine && !c.mine) return false;
    if (w.unseen && !c.unseen) return false;
    const text = (c.text || "").toLowerCase();
    return w.text.every((t) => text.includes(t));
  };
  function applyFilter() {
    const raw = ($("#filter") ? $("#filter").value : "").trim(), words = AO.orgWords(raw);
    // `kind:command` alone shows more than the bare page, so it is no filter: the + card stays
    const filtering = words.team !== null || words.state !== null || words.mine || words.unseen || words.text.length > 0;
    $$("#groups .sc").forEach((c) => {
      if (c.classList.contains("plus")) { c.hidden = filtering; return; }  // a filter hides the + card (§4.5a)
      c.hidden = !AO.orgPasses({ ...c.dataset, text: c.textContent }, words);
    });
    // A group with nothing left to show goes away with its header; the empty page says so once.
    // A team's card stays while no filter is set, sessions or none: it is where Start lives.
    sections().forEach((sec) => {
      sec.hidden = !$$(".sc", sec).some((c) => !c.hidden) && (filtering || !sec.dataset.team);
      sec.classList.toggle("filtering", filtering);  // a filter shows what it matched, folded or not
    });
    // a repo's line, and a project's heading, hide when the filter hides everything under them
    // (§4.9 *The Sessions page*, TD-725), and show again with the first match
    $$("#groups .rline").forEach((line) => {
      line.hidden = filtering && !sections().some((s) => s.dataset.repo === line.dataset.repo && !s.hidden);
    });
    $$("#groups .phead").forEach((head) => {
      head.hidden = filtering && !$$("#groups .rline").some((l) => l.dataset.project === head.dataset.project && !l.hidden);
    });
    syncLineFacets();
  }
  // The server derives the groups on every render and every delta (only it sees the whole fleet),
  // so a badge or `controllers` change moves cards between groups here without a page reload.
  // `groups` null means the flat grid: one unnamed section, no header anywhere.
  function syncGroups(gs, drop = false) {
    const box = $("#groups"); if (!box) return;
    $$(".startline", box).forEach((el) => el.remove());  // out of the way of the placing below; drawn again after
    box.classList.toggle("flat", !gs);
    const wanted = gs || [{ team: "", key: "", manager: "", ids: $$("#groups .sc:not(.plus)").map((c) => c.dataset.id), html: "" }];
    // a scrolled list keeps where the person left it (TD-205): every summary's boxes are read here,
    // before anything moves — the read forces a layout, and one taken halfway through the swap let
    // the page's scroll anchoring chase a section being moved, throwing the page to the top (TD-224).
    // They are put back in syncSummaries, once the face each sits in is shown: a hidden box takes no scrollTop.
    // What the last swap kept and no summary took back (a team whose summary went) is dropped first.
    Object.keys(scrollKept).forEach((k) => delete scrollKept[k]);
    $$(".tsum", box).forEach((sum) => (scrollKept[sum.dataset.team] = AO.scrolls(sum)));
    const keep = [], redrawn = [];
    let at = 0;  // where the next element goes among `#groups`' children: headings and lines count too
    const lines = $$("#groups .phead, #groups .rline"), kept = [];
    wanted.forEach((g) => {
      // a project heading or a repo's line (§4.9 *The Sessions page*, TD-725): swapped whole, in the server's order
      if (g.kind === "heading" || g.kind === "repo") {
        const tpl = document.createElement("template"); tpl.innerHTML = g.html.trim();
        const fresh = tpl.content.firstElementChild, old = lines.find((l) => l.dataset.key === g.key);
        const ringBack = !!old && old.contains(document.activeElement);  // a ringed line keeps the ring
        if (old) old.remove();
        const fsum = $(".tsum", fresh); if (fsum) showSummary(fsum);
        AO.placeAt(box, fresh, at++); kept.push(fresh);
        if (ringBack) fresh.focus({ preventScroll: true });
        return;
      }
      const key = g.key !== undefined ? g.key : g.team;
      let sec = sections().find((s) => (s.dataset.key !== undefined ? s.dataset.key : s.dataset.team) === key);
      if (!sec) {
        sec = document.createElement("section");
        sec.className = "tgroup"; sec.dataset.team = g.team;
        sec.innerHTML = '<div class="grid"></div>';
      }
      sec.dataset.key = key;
      sec.dataset.repo = g.repo || ""; sec.dataset.project = g.project || "";
      sec.dataset.manager = g.manager || "";
      sec.dataset.live = g.live || 0;
      let head = $(".ghead", sec);
      if (g.html) {
        if (!head) { head = document.createElement("div"); head.className = "row gap wrap ghead"; sec.prepend(head); }
        head.innerHTML = g.html;
        AO.applyHelpMarks(head);  // the header's *i* panel comes back as this browser left it
      } else if (head) head.remove();
      // a live team's summary (TD-176 slice 3): swapped whole, between the header and the grid
      let sum = $(".tsum", sec);
      if (g.summary) {
        const tpl = document.createElement("template"); tpl.innerHTML = g.summary.trim();
        const fresh = tpl.content.firstElementChild;
        showSummary(fresh);  // the person's own faces before it is inserted, so it lands at the height it keeps
        if (sum) {
          const kept = AO.denyWhys(sum);
          sum.replaceWith(fresh); AO.restoreDenyWhys(fresh, kept);
          redrawn.push(fresh);
        }
        else { const h = $(".ghead", sec); if (h) h.after(fresh); else sec.prepend(fresh); }
      } else if (sum) sum.remove();
      const grid = $(".grid", sec);
      (g.ids || []).forEach((id) => { const c = $(`#card-${CSS.escape(id)}`); if (c && c.parentElement !== grid) grid.appendChild(c); });
      // each member's lane count (TD-484): a sibling's claim moves this card's count with no delta of its own
      Object.entries(g.lanes || {}).forEach(([id, html]) => {
        const pill = $(`#card-${CSS.escape(id)} .r1 .pill`); if (!pill) return;
        const old = $(".lanecount", pill);
        if (old && old.outerHTML === html) return;
        if (old) old.remove();
        if (html) pill.insertAdjacentHTML("beforeend", html);
      });
      // the team's + card (TD-379): drawn by the server on a defined team, kept as it is, gone with the definition
      const plus = $(".sc.plus", grid);
      if (g.plus && !plus) { const tpl = document.createElement("template"); tpl.innerHTML = g.plus.trim(); grid.appendChild(tpl.content.firstElementChild); }
      else if (!g.plus && plus) { AO.handRing(plus); plus.remove(); }
      AO.placeAt(box, sec, at++);  // in the server's order
      keep.push(sec);
    });
    lines.forEach((l) => { if (!kept.includes(l)) { AO.handRing(l); l.remove(); } });
    sections().forEach((sec) => {
      if (keep.includes(sec)) return;
      // A card the server did not list keeps its place on the page — somewhere it can be seen: the
      // first group may now be a stopped team, folded (review of PR #226), so *No team* or a live
      // team is preferred.
      // never the director's section, which holds its card alone (§4.9 *The Sessions page*, TD-642)
      const dest = keep.find((k) => !k.dataset.team && k.dataset.key !== "director") || keep.find((k) => +k.dataset.live) || keep[0];
      const home = !drop && dest && $(".grid", dest);
      $$(".sc:not(.plus)", sec).forEach((c) => { if (home) home.appendChild(c); else { AO.handRing(c); c.remove(); } });
      sec.remove();
    });
    // the Repo page (`drop`, TD-740) is one repo's items: a card no item lists now is another repo's
    if (drop) {
      const ids = new Set(wanted.flatMap((g) => g.ids || []));
      $$("#groups .sc:not(.plus)").forEach((c) => { if (!ids.has(c.dataset.id)) { AO.handRing(c); c.remove(); } });
    }
    // a press out on a redrawn summary marked again, ended where it draws the effect (TD-1997). After the placing: the
    // re-mark draws the start lines again, and a line put among `#groups`' children would shift every later place
    redrawn.forEach((sum) => AO.remarkPresses(sum));
  }
  // The Repo page's items among a delta's groups (§4.5 screen 11, TD-740): the repo's line, its teams'
  // cards and its no-team strip — `repo_items`' test, on what the stream sends. `undefined` for the
  // flat page's `null`, which names no repo: the page keeps what it drew.
  AO.repoItems = function (gs, repo) {
    if (!gs) return undefined;
    return gs.filter((g) => g.key === "repo:" + repo || ((g.kind === "team" || g.kind === "strip") && g.repo === repo));
  };
  // A delta on the Org's stream, applied to the page's `#groups` (§4.5a *team groups*): a card swapped
  // or placed, the groups and the rollup re-sent. `repo` is the Repo page's (TD-740): only its items
  // are kept, and a new card of another repo is never put in.
  function groupsEvent(ev, repo) {
    const cut = (gs) => (repo ? AO.repoItems(gs, repo) : gs);
    const sync = (gs) => { const got = cut(gs); if (got !== undefined) syncGroups(got, !!repo); };
    if (ev.event === "session") {
      const old = $(`#card-${CSS.escape(ev.id)}`);
      const tpl = document.createElement("template"); tpl.innerHTML = ev.html.trim();
      const fresh = tpl.content.firstElementChild;
      if (old) {
        // a delta redraws the card; a menu the person has open stays open (TD-121), as a Deny reason stays typed
        // and a ringed card stays ringed (TD-124)
        const kept = AO.denyWhys(old), menu = !!$("details.more[open]", old), ring = document.activeElement === old;
        old.replaceWith(fresh); AO.restoreDenyWhys(fresh, kept);
        if (ring) fresh.focus({ preventScroll: true });
        const d = menu && $("details.more", fresh); if (d) d.open = true;
        AO.remarkPresses(fresh);  // a press out on it marked again, ended where it draws the effect (TD-1997)
      }
      else if (!repo || (cut(ev.groups) || []).some((g) => (g.ids || []).includes(ev.id))) {
        // syncGroups below moves it into its own group; with no grid yet (a repo's first strip), the box holds it
        const grid = $("#groups .tgroup .grid") || $("#groups");
        if (grid) grid.appendChild(fresh);
      }
      // TD-156 (g): Paul saw two cards named designer-ao-1 after a resume superseded the exited
      // record of that name. The swap above is by id, so a second element needs a second insert
      // of one id, and the cause is not reproduced yet; until it is, a delta leaves one card per id.
      $$(`[id="card-${CSS.escape(ev.id)}"]`).slice(1).forEach((dup) => dup.remove());
      if (ev.groups !== undefined) sync(ev.groups);
      if (ev.rollup !== undefined) AO.swapRollup(ev.rollup);
      AO.markPopped(fresh);
      layout();
    } else if (ev.event === "gone") {
      const c = $(`#card-${CSS.escape(ev.id)}`); if (c) { AO.handRing(c); c.remove(); }
      AO.remarkPresses(document.body);  // a press whose card went ends with it (TD-1997)
      if (ev.groups !== undefined) sync(ev.groups);
      if (ev.rollup !== undefined) AO.swapRollup(ev.rollup);
      layout();
    } else if (ev.event === "groups") {
      // the repo facts or a doing call moved (TD-176): the summaries are in the groups
      sync(ev.groups);
      if (ev.rollup !== undefined) AO.swapRollup(ev.rollup);
      layout();
    }
    if (Object.keys(AO.starts).length) AO.drawStarts();
  }
  // The presses on a team's card — Start, Wind down, Stop now, Forget all, Apply, the fold, a facet's
  // selector — the same on the Org and on the Repo page (TD-740), which draws the cards by the same partials
  function wireGroups(box) {
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-team-act]");
      // a concluded team's Start closes its sessions first, and its confirm names them (TD-099); a
      // Start reads the lanes first (TD-265)
      if (b && b.dataset.teamAct === "start") return startPress(b);
      if (b) return b.dataset.confirm && !confirm(b.dataset.confirm) ? undefined : teamAct(b.dataset.team, b.dataset.teamAct, b);
      const fa = e.target.closest("[data-forget-all]");
      if (fa) return confirm(fa.dataset.confirm) ? forgetAll(fa) : undefined;
      const ap = e.target.closest("[data-flow-apply]");
      if (ap) return confirm(ap.dataset.confirm) ? flowApply(ap) : undefined;
      const f = e.target.closest("[data-fold]");
      if (f) return toggleFold(f.closest(".tgroup"));
      // the header's row is the fold's mouse target (TD-194): not a press on its controls, links,
      // inputs or marks, nor one that ends a text selection, so a name can still be copied
      const head = e.target.closest(".tgroup > .ghead");
      if (head && $(".fold", head) && !e.target.closest(FOLD_SKIP) && !String(window.getSelection ? window.getSelection() : "")) {
        return toggleFold(head.parentElement);
      }
      const p = e.target.closest(".tsum .seg[data-pick] button");
      if (p && !p.disabled) pickSummary(p);
    });
  }
  Object.assign(AO, { orgLayout: layout, orgSyncGroups: syncGroups, orgGroupsEvent: groupsEvent });  // run under node by tests/test_ui_org_plus.py (TD-390)
  // ---- a team's card: the fold, and a request in flight (design §4.5a *team card: fold*) ----
  // Any team with sessions folds to its header, by the header's row or its *n sessions* button. A
  // team opens as it did before anyone chose — open while something is live (a concluded team is
  // live), folded with nothing live — and a person's choice, once pressed, wins whatever the team's
  // state becomes (TD-194). *No team* is a section, not a card, and never folds.
  const foldKey = (team) => "fold:" + team;
  const FOLD_SKIP = "button, a, input, select, textarea, summary, label, .badge, .pill, .helppanel, .answeredmark, .prswaiting, .flowchanged";
  AO.teamFolded = (team, live, get) => !!team && !!get(foldKey(team), !+live);
  const isFolded = (sec) => !!$(".ghead .fold", sec) && AO.teamFolded(sec.dataset.team, sec.dataset.live, store.get);
  // a repo's line draws its Repo facet only while no card of the repo shows one (§4.5a *team card: Repo
  // facet*, TD-1189): each card `{hidden, folded, filtering, facet}` — folded hides the summary unless a
  // filter is set; a repo with no team, or every card hidden, folded or drawing no Repo facet, shows the line's
  AO.lineFacetShown = (cards) => !cards.some((c) => !c.hidden && (!c.folded || c.filtering) && c.facet);
  function syncLineFacets() {
    $$("#groups .rline").forEach((line) => {
      const f = $(".rcompact", line); if (!f) return;  // the compact facet; the whole (`.rsum`) is the Repo page's (TD-1240)
      const cards = sections().filter((s) => s.dataset.repo === line.dataset.repo).map((s) => ({
        hidden: s.hidden, folded: isFolded(s), filtering: s.classList.contains("filtering"), facet: !!$(".tsum > .frepo", s),
      }));
      f.hidden = !AO.lineFacetShown(cards);
    });
  }
  function toggleFold(sec) {
    store.set(foldKey(sec.dataset.team), !isFolded(sec));
    syncTeams();
  }
  // a press on the rollup's *answer needed* or *asked you* (§4.5a *Sessions: rollup*, TD-924): the
  // filter box cleared first, since the count reads every counted session whatever the filter shows,
  // then the team it goes to opened when folded, the opening stored as a press on its header is
  AO.rollupGo = function (team, filter, folded, set) {
    if (filter) filter.value = "";
    if (team && folded) set(foldKey(team), false);
  };
  // ---- the rollup's rows (design §4.5a *Sessions: rollup*, *rollup: press and menus*; TD-1203, built by
  // TD-1204). A row's key is its layout item's (`team:<name>`, `repo:<name>`, `strip:<repo>`, `norepo`) and
  // its hash the URL's (`team=<name>`, …): a press lands on the item, a load with the hash does once.
  const HASH_KEY = { team: "team:", repo: "repo:", strip: "strip:" };
  AO.rollupKey = function (hash) {
    const h = String(hash || "").replace(/^#/, "");
    if (h === "norepo") return "norepo";
    const at = h.indexOf("="), kind = h.slice(0, at), name = at > 0 ? h.slice(at + 1) : "";
    if (!(kind in HASH_KEY) || !name) return "";
    try { return HASH_KEY[kind] + decodeURIComponent(name); } catch (e) { return ""; }
  };
  AO.rollupHash = function (key) {
    if (key === "norepo") return "norepo";
    const kind = Object.keys(HASH_KEY).find((k) => key.startsWith(HASH_KEY[k]));
    return kind ? `${kind}=${encodeURIComponent(key.slice(HASH_KEY[kind].length))}` : "";
  };
  // the press: the filter box cleared when it hides the target, a folded team opened and the opening stored,
  // the heading scrolled into view below the held bar and marked for 1.2 s, the hash written. False when the
  // page draws nothing of that key, and nothing moves.
  function rollupLand(key) {
    const find = () => $$("#groups [data-key]").find((el) => el.dataset.key === key);
    let el = find(); if (!el) return false;
    const f = $("#filter");
    if (f && f.value && !el.getClientRects().length) { f.value = ""; layout(); el = find() || el; }
    if (el.classList.contains("tgroup") && isFolded(el)) { AO.rollupGo(el.dataset.team, null, true, store.set); layout(); el = find() || el; }
    const head = $(".ghead", el) || el;
    head.scrollIntoView({ block: "start" });
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      head.classList.add("landed"); setTimeout(() => head.classList.remove("landed"), 1200);
    }
    history.replaceState(null, "", "#" + AO.rollupHash(key));
    return true;
  }
  // the two menus, one open at a time; a delta's swap waits while one is (`AO.swapRollup`), and on close
  // focus goes back to the same row's same button, found by the row's key, or the first row's link
  let rollupMenu = null, rollupHeld = null;
  function rollupClose(refocus) {
    if (!rollupMenu) return;
    const { btn, menu } = rollupMenu;
    menu.hidden = true; btn.setAttribute("aria-expanded", "false"); rollupMenu = null;
    if (rollupHeld !== null) {
      const row = btn.closest("tr").dataset.row, which = btn.dataset.menu, html = rollupHeld;
      rollupHeld = null; AO.swapRollup(html);
      // focus goes back only on a close from the menu itself (Esc, an item): a press elsewhere keeps its own
      if (refocus) { const to = rollupButton(row, which) || $("#rollup .ru-go"); if (to) to.focus({ preventScroll: true }); }
    } else if (refocus) btn.focus({ preventScroll: true });
  }
  const rollupButton = (row, which) => {
    const tr = $$("#rollup tr[data-row]").find((el) => el.dataset.row === row);
    return tr ? $(`[data-menu="${which}"]`, tr) : null;
  };
  function rollupOpen(btn) {
    if (rollupMenu && rollupMenu.btn === btn) return rollupClose(true);
    const row = btn.closest("tr").dataset.row, which = btn.dataset.menu;
    rollupClose(false);
    // the close may have applied a held swap: the button pressed is then the fresh row's, found by its key
    if (!btn.isConnected) btn = rollupButton(row, which);
    if (!btn) return;
    const menu = btn.nextElementSibling;
    menu.hidden = false; btn.setAttribute("aria-expanded", "true"); rollupMenu = { btn, menu };
    const first = $("[role=menuitem]", menu); if (first) first.focus();
  }
  AO.swapRollup = function (html) {
    const box = $("#rollup"); if (!box) return;
    if (rollupMenu) { rollupHeld = html; return; }
    box.innerHTML = html;
    syncSummaries();  // the window's PR words and the copied counts, which the server's markup does not know
  };
  function rollupKeys(e) {
    if (!rollupMenu || !(rollupMenu.menu.contains(e.target) || e.target === rollupMenu.btn)) return;
    const items = $$("[role=menuitem]", rollupMenu.menu), i = items.indexOf(document.activeElement);
    // the menu's keys are its own: the page's ring (`j` / `k`, the arrows) never moves past an open menu
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); rollupClose(true); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); e.stopPropagation();
      const n = items.length, j = e.key === "ArrowDown" ? (i + 1) % n : (i - 1 + n) % n;
      if (items[j]) items[j].focus();
    } else if (e.key === "Tab") rollupClose(false);
  }
  // the rollup (TD-1204): a row's press, its two menus, an Agents pill typing `state:<word>` into the filter
  // box (pressed again, it takes the word out); a press outside an open menu closes it. The Org page's init
  // calls it once with its `#rollup` box (its own function so a probe can wire a fake box, TD-1830).
  AO.rollupWire = function (rollupBox) {
    rollupBox.addEventListener("click", rollupPress);
    rollupBox.addEventListener("keydown", rollupKeys);
    // …never for a press whose target a held swap has just replaced: that press opened the menu now open
    document.addEventListener("click", (e) => {
      if (rollupMenu && e.target.isConnected && !rollupMenu.menu.parentElement.contains(e.target)) rollupClose(false);
    });
    // `Esc` with focus outside the menu closes it too, as every pop-up menu's (§4.5a *every page: a pop-up menu*,
    // TD-1337); from inside it, `rollupKeys` has already closed it and put focus back
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && rollupMenu) rollupClose(!document.activeElement || document.activeElement === document.body);
    });
  };
  // a press inside the rollup: a menu's button, an item (the menu closed first, then the act with its
  // control's own confirm, or the link), a row anywhere but its buttons, an Agents pill, *n from teams*
  function rollupPress(e) {
    const btn = e.target.closest("[data-menu]");
    if (btn) { e.preventDefault(); return rollupOpen(btn); }
    const item = e.target.closest("[role=menuitem]");
    if (item) {
      rollupClose(true);
      if (item.dataset.press) {
        const sec = sections().find((s) => s.dataset.key === "team:" + item.dataset.team);
        const b = sec && $$(".ghead [data-team-act]", sec).find((x) => x.dataset.teamAct === item.dataset.press);
        if (b) b.click();
        return;
      }
      if (!item.matches("[data-open-team], [data-open-card]")) return;  // Add entry…'s own handler, or a link
    }
    const go = e.target.closest("[data-open-team], [data-open-card]");
    if (go) {
      e.preventDefault();
      const team = go.dataset.openTeam || "", sec = team ? sections().find((s) => s.dataset.team === team) : null;
      AO.rollupGo(team, $("#filter"), !!sec && isFolded(sec), store.set);
      layout();
      const at = document.getElementById(go.getAttribute("href").slice(1));
      if (at) at.scrollIntoView({ block: "start" });
      return;
    }
    const pill = e.target.closest("[data-state-filter], [data-word-filter]");
    if (pill) {
      const f = $("#filter");
      f.value = AO.orgToggleWord(f.value, pill.dataset.wordFilter || "state:" + pill.dataset.stateFilter);
      return layout();
    }
    const row = e.target.closest("tr[data-row]");
    if (row && !e.target.closest(".ru-menu, button, .ru-tot a")) { e.preventDefault(); rollupLand(row.dataset.row); }
  }
  function syncTeams() {
    sections().forEach((sec) => {
      const team = sec.dataset.team, b = $(".ghead .fold", sec), head = $(".ghead", sec);
      const folded = isFolded(sec);
      sec.classList.toggle("folded", folded);
      // what the button shows and hides: the card's body, the summary and the grid, by id — the
      // summary keeps the server's `tsum-<team>`, which the rollup's links land on
      const body = [$(".tsum", sec), $(".grid", sec)].filter(Boolean);
      body.forEach((el) => { if (!el.id) el.id = `tgrid-${team}`; });
      if (b) {
        // live and ended apart, as the server drew it (§4.5a *team card: fold*, TD-3042; cards.fold_label)
        const live = +b.dataset.live || 0, ended = +b.dataset.ended || 0;
        const words = [live ? `${live} live` : "", ended ? `${ended} ended` : ""].filter(Boolean).join(" · ");
        b.textContent = `${folded ? "▸" : "▾"} ${words || "0 live"}`;
        b.setAttribute("aria-expanded", folded ? "false" : "true");
        b.setAttribute("aria-controls", body.map((el) => el.id).join(" "));
      }
      // a folded team's header is a stop in the ring in place of its cards (§4.5a *Sessions: keys*)
      if (head) { if (b) head.tabIndex = folded ? 0 : -1; else head.removeAttribute("tabindex"); }
    });
    // a header re-rendered for a delta must not re-arm a request in flight
    $$("#groups .ghead [data-team-act]").forEach((b) => (b.disabled = pendingTeams.has(b.dataset.team)));
    $$("#groups .ghead [data-forget-all]").forEach((b) => (b.disabled = pendingTeams.has(b.dataset.forgetAll)));
    syncAnsweredMarks();  // …nor lose the answered-for-you mark the browser counted (§4.9b)
    syncSummaries();
    syncLineFacets();  // a fold or a swap may show or hide a card's Repo facet (TD-1189)
  }
  // ---- a team's summary: its selectors (design §4.5a *team card: Repo facet*, *Answer needed /
  // Doing*, TD-176 slice 3). Every variant is in the markup; these pick which shows. The window
  // picker is **one value per browser** for every picker on the page; the Technical debt selector
  // is remembered per team; the answer / doing toggle is the person's until the set of pending
  // answers changes, and a new one flips it back to *answer*. TDs in motion's *in motion · completed*
  // is stored per team, as the fold is: a stored pick wins whatever the team then holds, and until one
  // the server's default — *in motion* while the team holds a claim (TD-1189).
  AO.motionFace = (team, dflt, get) => {
    const v = get("motion:" + team, dflt || "motion");
    return v === "motion" || v === "completed" ? v : dflt || "motion";  // a stale key never blanks the facet
  };
  const faceFlip = {};  // team → {key, face}: a flip, held while the pending answers are the same
  const scrollKept = {};  // team → the summary's scrolled boxes, from the swap to the next sync
  function summaryState(sum) {
    const team = sum.dataset.team, key = sum.dataset.answerKey || "";
    const flip = faceFlip[team];
    const face = flip && flip.key === key ? flip.face : sum.dataset.faceDefault || "doing";
    const motion = AO.motionFace(team, sum.dataset.motionDefault, store.get);
    return { led: store.get("led:" + team, "open"), win: store.get("win", "day"), face, motion };
  }
  function syncSummaries() {
    AO.showDoingAges(); // the Doing rows just swapped in: their tooltips in the reader's clock (TD-232)
    syncRollup();
    $$(".tsum").forEach((sum) => {
      showSummary(sum);
      AO.restoreScrolls(sum, scrollKept[sum.dataset.team]); delete scrollKept[sum.dataset.team];
    });
  }
  function syncRollup() {
    // the rollup's window picker is the same one value (§4.5a *Sessions: rollup*), and its *in the
    // Inbox* is the top bar's count
    const ro = $("#rollup .rollup");
    if (ro) {
      const win = store.get("win", "day");
      $$(".wv", ro).forEach((el) => (el.hidden = el.dataset.wv !== win));
      $$(".seg[data-pick=win] button", ro).forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === win ? "true" : "false"));
      const n = $("#personneeds"), into = $("[data-inbox-needs]", ro);
      if (n && into) into.textContent = n.textContent.trim() || "0";
      const q = $("#queueneeds"), qinto = $("[data-queue-needs]", ro);  // *q on the Queue*: the tab's number
      if (q && qinto) qinto.textContent = q.textContent.trim() || "0";
      // …and *m overdue* beside it (§4.5 screen 1, TD-178), from the last poll; unknown keeps what it showed
      const od = $("[data-inbox-overdue]", ro);
      if (od && overdueN !== null) { od.textContent = String(overdueN); od.parentElement.classList.toggle("hidden", !overdueN); }
    }
  }
  function showSummary(sum) {
    const st = summaryState(sum);
    $$(".lv", sum).forEach((el) => (el.hidden = el.dataset.lv !== st.led));
    $$(".wv", sum).forEach((el) => (el.hidden = el.dataset.wv !== st.win));
    $$(".fv", sum).forEach((el) => (el.hidden = el.dataset.fv !== st.face));
    $$(".mv", sum).forEach((el) => (el.hidden = el.dataset.mv !== st.motion));
    $(".fface", sum)?.classList.toggle("answering", st.face === "answer" && !!sum.dataset.answerKey);
    $$(".seg[data-pick]", sum).forEach((seg) => {
      const v = st[seg.dataset.pick];
      $$("button", seg).forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === v ? "true" : "false"));
    });
  }
  function pickSummary(b) {
    const sum = b.closest(".tsum"), pick = b.closest(".seg").dataset.pick, v = b.dataset.v;
    if (pick === "win") store.set("win", v);
    else if (!sum) return;
    else if (pick === "led") store.set("led:" + sum.dataset.team, v);
    else if (pick === "motion") store.set("motion:" + sum.dataset.team, v);
    else faceFlip[sum.dataset.team] = { key: sum.dataset.answerKey || "", face: v };
    syncSummaries();
  }
  // design §4.5a team card **Forget all** (TD-071 item 1): the Forget each card carries, one after
  // another — the same route and the same `remove` — so a record the agent refuses (a suspended one,
  // §4.8a) is refused in its own words and the rest go on. The cards leave as the removals land.
  async function forgetAll(btn) {
    const team = btn.dataset.forgetAll, ids = (btn.dataset.ids || "").split(" ").filter(Boolean);
    if (pendingTeams.has(team)) return;
    pendingTeams.add(team); btn.disabled = true;
    let gone = 0;
    // timed as one press, from its first removal to its last drawn (§4.5 *Responsiveness*, TD-3191)
    await AO.timePress("forget_all", async (clock) => {
    try {
      for (const id of ids) {
        try {
          await clock.sent(() => AO.act(id, "remove", {}));
          gone++;
          const c = $(`#card-${CSS.escape(id)}`); if (c) { AO.handRing(c); c.remove(); }
        } catch (err) { AO.toast(`${id}: ${err.message}`); }
      }
    } finally { pendingTeams.delete(team); btn.disabled = false; }
    AO.toast(`${team}: forgot ${gone} of ${ids.length}`, gone === ids.length);
    });
  }
  // A stop returns before its manager does (design §4.9: the members settle first, which is minutes).
  // Nothing pushes that outcome, so the page asks for it — bounded, and only while one is pending —
  // rather than leaving a failure nobody ever sees (design §4.5 "Errors"; review of PR #124).
  async function watchStop(name, manager) {
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 5000));
      let rows = [];
      try { rows = (await (await fetch("/api/teams")).json()).teams || []; } catch (e) { continue; }
      const row = rows.find((t) => t.name === name);
      if (!row) return;
      if (row.error) { AO.toast(`${name}: ${row.error}`); return; }
      if (!row.stopping) { AO.toast(`${name}: ${manager} stopped`, true); return; }
    }
    AO.toast(`${name}: ${manager} is still stopping — see the agent log`);
  }
  // The button is not the guard: a stop moves its members' states at once, each delta re-renders
  // the header, and the fresh Stop would be pressable while the first request is still out — a
  // second wrap-up prompt to every member (review of PR #183). The team's name is the guard.
  const pendingTeams = new Set();
  // design §4.5a team card **Start** (TD-262, built by TD-265; TD-563): what every lane the start creates —
  // the members', the manager's where it has one — holds is read on
  // the press. Every lane empty opens the Start anyway / Cancel dialog in place of starting — one
  // confirm, a concluded team's closes as its second line; otherwise a concluded team's own confirm
  // carries the lane line, and the start's toast says it. A ledger that cannot be read opens nothing.
  async function startPress(b) {
    const name = b.dataset.team;
    if (pendingTeams.has(name) || b.dataset.reading) return;  // one press at a time, the read included
    b.dataset.reading = "1";
    let picks = null;
    try {
      const r = await fetch(`/api/teams/${encodeURIComponent(name)}/lanes`);
      if (r.ok) picks = await r.json();
    } catch (e) {
    } finally {
      delete b.dataset.reading;
    }
    const line = (picks && picks.line) || "";
    // what no lane will take (§4.5a team card **Start**, TD-1573, built by TD-1687): every confirm carries it
    const noLane = (picks && picks.no_lane_line) || "";
    const said = [line, noLane].filter(Boolean).join(" ");
    if (picks && picks.empty) {
      const dlg = $("#startdlg");
      $("#starthead").textContent = `Start ${name}?`;
      $("#starttext").textContent = "Nothing to pick: every lane is empty, so the team will wind down as soon as it starts.";
      // the definition's renames and removals (§4.9, TD-706), then a concluded team's closes
      // …and the busy seats it leaves running (§4.9a *A busy seat is left alone*, TD-1569)
      const first = [b.dataset.moved || "", b.dataset.closes ? `It first closes ${b.dataset.closes}.` : "", b.dataset.leaves || ""].filter(Boolean);
      $("#startcloses").textContent = first.join(" ");
      $("#startcloses").hidden = !first.length;
      $("#startlanes").textContent = line;
      $("#startnolane").textContent = noLane;  // under the lane line
      $("#startnolane").hidden = !noLane;
      if (dlg.open) return;
      dlg.returnValue = "";
      dlg.addEventListener("close", () => { if (dlg.returnValue === "go") teamAct(name, "start", b, true, said); }, { once: true });
      return dlg.showModal();
    }
    if (b.dataset.confirm && !confirm(b.dataset.confirm + (said ? `\n\n${said}` : ""))) return;
    return teamAct(name, "start", b, false, said);
  }

  // design §4.5a team card **flow changed — Apply** (§4.9c *Switching*, TD-309): `ao team flow <team>
  // --apply`'s act, one toast per member it applied, skipped or left with a reader, in its own words
  async function flowApply(btn) {
    const name = btn.dataset.flowApply;
    btn.disabled = true;
    await AO.timePress("flow_apply", async (clock) => {
    try {
      const r = await clock.fetch(`/api/teams/${encodeURIComponent(name)}/flow/apply`, { method: "POST" });
      let o = {}; try { o = await r.json(); } catch (e) {}
      if (!r.ok) throw new Error(o.detail || r.statusText);
      const lines = [...(o.applied || []), ...(o.skipped || []), ...(o.stays || [])].map((d) => d.line);
      if (!lines.length) AO.toast(`${name}: every live record already matches ${o.flow || "the definition"}`, true);  // no flow: its seats (TD-399)
      lines.forEach((l) => AO.toast(`${name}: ${l}`, true));
    } catch (e) {
      AO.toast(`${name}: ${e.message}`);
      btn.disabled = false;
    }
    });
  }

  // design §4.5a *Settings page: Teams* **flow** (§4.9c *Switching*, TD-356, TD-359; the team card's
  // **Flow** pick moved there, TD-418): a Save writes the setting and nothing more — no confirm,
  // nothing relaunched; the running team moves on **Apply**, the one gate. The toast says which, and
  // what **Add entry**'s feature now opens
  AO.flowSet = (name, o) => {
    const moved = (o.differences || []).length;
    AO.toast(`${name}: flow set to ${o.flow}${moved ? " — Apply on the team card to switch the running team" : ""}`, true);
    if (o.feature) AO.toast(`${name}: Add entry's feature now opens a ${o.feature}`, true);
  };

  async function teamAct(name, what, btn, anyway = false, lanes = "") {
    if (pendingTeams.has(name)) return;
    pendingTeams.add(name);
    const stop = what !== "start";
    const url = `/api/teams/${encodeURIComponent(name)}/${stop ? "stop" : "start"}`;
    btn.disabled = true;
    // Start, Wind down and Stop now each timed as `team_<its data-team-act>` (§4.5 *Responsiveness*, TD-3191)
    await AO.timePress(`team_${what}`, async (clock) => {
    try {
      const r = await clock.fetch(url, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ now: what === "stopnow", anyway }),
      });
      let o = {}; try { o = await r.json(); } catch (e) {}
      // A refused start created nothing (design §4.9): the agent's own message is the whole report,
      // in a toast, as every other RPC error on this page is (design §4.5 "Errors").
      if (!r.ok) throw new Error(o.detail || r.statusText);
      // a concluded team's Start closed its sessions first (TD-099): said, since the cards it drew are gone
      const shut = (o.closed || []).length ? ` (closed ${(o.closed || []).map((c) => c.name).join(", ")} first)` : "";
      AO.toast(o.text || `${name}: ${(o.sessions || []).length} session${(o.sessions || []).length === 1 ? "" : "s"} started${shut}`, true);
      (o.moved || []).forEach((l) => AO.toast(`${name}: ${l}`, true));  // the definition's renames and removals (TD-706)
      // the busy seats the start left running (§4.9a, TD-1569): said, since the page's start returns no text
      const left = (o.left_running || []).map((x) => `${x.name} (${x.state})`);
      if (left.length) AO.toast(`${name}: left running: ${left.join(", ")}`, true);
      if (lanes) AO.toast(`${name}: ${lanes}`, true);  // what the lanes held at the press (TD-265)
      // The same two things `ao team start|stop` says and a request could not: a member the
      // definition starts interactive is out of its manager's reach (design §9 invariant 5), and the
      // manager's own stop happens after the response (review of PR #124).
      (o.out_of_reach || []).forEach((who) =>
        AO.toast(`${name}: ${who} is interactive, so its manager cannot act on it — §9 invariant 5`));
      // TD-042: a brief written for one night cannot start the next. The team started; this is a note.
      (o.unrepeatable || []).forEach((w) => AO.toast(`${name}: ${w}`));
      // What `ao team start` prints to stderr and the team still started on: a techlead seat without
      // its primer, or one that came up under another id (design §4.9b).
      (o.notes || []).forEach((w) => AO.toast(`${name}: ${w}`));
      if (o.manager) watchStop(name, o.manager);
      // a switched team's mark moves no session, so no delta redraws its card: the page is read again (TD-2573)
      if (btn.dataset.run !== undefined) setTimeout(() => { if (!$("dialog[open]")) location.reload(); }, 1200);
    } catch (e) {
      AO.toast(`${name}: ${e.message}`);
    } finally {
      pendingTeams.delete(name);
      btn.disabled = false;
      syncTeams();  // the button on the page now may not be the one that was pressed
      if (AO.teamHeadMoved) AO.teamHeadMoved();  // the team page's head (§4.5a *Team page: the head*, TD-2059)
    }
    });
  }

  // ---- Inbox (design §4.5 screen 6, §4.5a **Inbox page**; TD-069 step 1) ----
  // The rows are rendered by the server, by the same template the page was rendered with, and a
  // poll swaps a whole section's markup: nothing here composes markup out of what a session wrote.
  // What lives in the browser is what belongs to this browser — the filter, the FYI fold — exactly
  // as the Org's filter and team folds do.
  const IN_SECS = ["needs", "steering", "waiting", "answered", "later", "fyi", "snoozed"];
  let landed = "";  // the row a `?row=` link landed on: marked until the page is left, across the poll's swaps

  // §4.5a **Snooze**: 1 h · tomorrow 08:00 · a date. Returned as a UTC instant, whole seconds,
  // which is what the entry stores; the prompt is in the person's own clock.
  // A board item's `Hide until:` date (§4.5a Snooze ▾: +1 day · +1 week · a date), counted from today
  // as a mail entry's snooze counts from now, never from the item's own `Due:` (TD-1349), on this
  // browser's own calendar — the board's dates are civil dates, never instants. Put on the board's
  // form takes its offered `Due:` from here too.
  function boardDue(when) {
    const day = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const d = new Date();
    if (when === "1d" || when === "1w") { d.setDate(d.getDate() + (when === "1d" ? 1 : 7)); return day(d); }
    const s = prompt("Snooze to… (YYYY-MM-DD)", (d.setDate(d.getDate() + 1), day(d)));
    if (!s) return null;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s.trim())) { AO.toast(`${s}: a date is YYYY-MM-DD`); return null; }
    return s.trim();
  }

  function snoozeUntil(when) {
    const iso = (d) => new Date(d.getTime() - d.getMilliseconds()).toISOString().replace(/\.\d+Z$/, "Z");
    const d = new Date();
    if (when === "1h") { d.setHours(d.getHours() + 1); return iso(d); }
    if (when === "tomorrow") { d.setDate(d.getDate() + 1); d.setHours(8, 0, 0, 0); return iso(d); }
    if (when === "1d") { d.setDate(d.getDate() + 1); return iso(d); }  // the promote row's (§4.5a)
    if (when === "1w") { d.setDate(d.getDate() + 7); return iso(d); }
    const local = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const s = prompt("Snooze until… (YYYY-MM-DDTHH:MM, your own clock)", local);
    if (!s) return null;
    const t = new Date(s.trim());
    if (isNaN(t)) { AO.toast(`${s}: not a time I can read`); return null; }
    if (t <= new Date()) { AO.toast("that time has passed: a snooze goes forwards"); return null; }
    return iso(t);
  }

  // design §4.5a **Inbox: section heading, the i mark** (§4.5 screen 6 *Layout*, TD-082). The mark
  // is a `<button>`, so Enter and Space press it; the paragraph it holds is in the page always and
  // merely `hidden`, because it is also the button's `aria-describedby` and a description may
  // point at a hidden node but never at a missing one. Pressed, it opens **in place** under the
  // heading, pushing the rows down rather than covering one; which are open is remembered here.
  // Inside FYI's `<summary>` the press must not also fold the section, which is the stopPropagation.
  function setupInfoMarks() {
    $$(".inboxpage .imark").forEach((b) => {
      const para = document.getElementById(b.dataset.info);
      if (!para) return;
      const key = "inboxinfo:" + b.dataset.info;
      const show = (on) => { para.hidden = !on; b.setAttribute("aria-expanded", on ? "true" : "false"); if (on) para.classList.remove("peek"); };
      show(store.get(key, false));
      b.addEventListener("click", (e) => {
        e.preventDefault(); e.stopPropagation();
        const on = para.hidden;
        show(on); store.set(key, on);
      });
      // §4.5a: *a tooltip on hover **and keyboard focus***. `title` is the hover one — the UA's,
      // which is also what a page with no script still has — but no browser shows a `title` to a
      // keyboard, so focus gets the same words the other way: the very paragraph, floated over the
      // rows rather than pushing them down, which is what a press does. The same node, so the
      // tooltip and the description cannot drift apart. `:focus-visible`, so a mouse press — which
      // focuses too, and opens the paragraph in place — does not also float a copy of it.
      b.addEventListener("focus", () => { if (para.hidden && b.matches(":focus-visible")) para.classList.add("peek"); });
      b.addEventListener("blur", () => para.classList.remove("peek"));
    });
  }
  // §4.10 *Told on Telegram when nobody is looking* (TD-319 slice 3): `/inbox?row=<key>` scrolls to that
  // row and marks it — the rail cleared first when its picks hide it, a snoozed row's box opened — and
  // says *that row is gone — it was answered* when the page has no such row
  function landOn(id) {
    const find = () => $$(".inboxpage .mailrow").find((r) => r.dataset.msg === id);
    let r = find();
    if (r && r.hidden && $("#railclear")) { $("#railclear").click(); r = find(); }
    const gone = $("#landgone");
    if (!r) { if (gone) gone.classList.remove("hidden"); return; }
    landed = id;
    const box = r.closest("details"); if (box) box.open = true;
    r.classList.add("landed");
    r.focus({ preventScroll: true }); r.scrollIntoView({ block: "center" });
  }
  // §4.10: **Dismiss all** — the entries this browser has **on screen**, by id, never
  // *everything FYI holds now*: mail that arrived after the page was drawn is what must not go
  // unseen. The confirm says the number it is about, and the ids come off the DOM for that
  // reason. It sits in FYI's `<summary>`, so its press must not also fold the section.
  // §4.5a *Inbox: Answered for you, Dismiss all* (TD-599) is the same press on that group's rows,
  // with its own words: an answer dismissed takes its Overrule with it. The Queue's cards carry the
  // same press on a card's *Answered for you* and *FYI* (§4.5 screen 12, TD-828): `rows` is a selector,
  // or a function answering the rows, and `refresh` re-reads the page it is on.
  AO.DISMISS_ASK = {
    fyi: (n) => `Dismiss ${n} FYI ${n === 1 ? "entry" : "entries"}? Only the ones on screen now — anything that arrives after this is untouched.`,
    answered: (n) => `Dismiss the ${n} ${n === 1 ? "answer" : "answers"} on screen? Their Overrule goes with them.`,
  };
  AO.dismissOnScreen = (btn, rows, empty, ask, refresh) => {
    if (btn) btn.addEventListener("click", async (e) => {
      e.preventDefault(); e.stopPropagation();
      const on = typeof rows === "function" ? rows() : $$(rows);
      const ids = [...on].filter((r) => !r.hidden).map((r) => r.dataset.msg).filter(Boolean);  // on screen: a row the rail hides is not
      if (!ids.length) return AO.toast(empty, true);
      if (!confirm(ask(ids.length))) return;
      await AO.timePress("dismiss_all", async (clock) => {
        try {
          await clock.sent(() => act("person", "dismiss", { msg: ids }));
          AO.toast(`dismissed ${ids.length} — the sender is told where one was owed`, true);
        } catch (err) { AO.toast(`dismiss failed: ${err.message}`); }
      });
      if (refresh) refresh();
    });
  };

  AO.inbox = function () {
    const f = $("#ifilter");
    setupInfoMarks();
    $("#sec-fyi").open = store.get("inboxfyi", false);  // folded by default, remembered here
    // …but a fold the find opened is the find's, not the person's (§4.5 screen 6 *Find*)
    $("#sec-fyi").addEventListener("toggle", () => {
      if (findOpened.has("sec-fyi")) { if (!$("#sec-fyi").open) findOpened.delete("sec-fyi"); return; }
      store.set("inboxfyi", $("#sec-fyi").open);
    });
    // §4.9b *Answered for you*: open until the person folds it, and remembered here as FYI's is
    const ans = $("#sec-answered");
    if (ans) {
      ans.open = store.get("inboxanswered", true);
      ans.addEventListener("toggle", () => { store.set("inboxanswered", ans.open); markAnsweredSeen(); });
    }
    // the board's *not shown* fold (TD-220): its rows join the rail's *board items* while it is open
    document.addEventListener("toggle", (ev) => { if (ev.target.matches && ev.target.matches("details.boardfold")) inboxFilter(); }, true);
    // design §4.5 screen 6 *The rail* (TD-135): the picks are the page's URL. A bare `/inbox` takes
    // the browser's last picks and writes them back into the URL, so a link copied from the bar is
    // always the page as seen; a press is a history entry, so Back undoes it; typing is not.
    const fromUrl = AO.railPicks(location.search);
    const landing = AO.rowOfKey(new URLSearchParams(location.search).get("row"));  // read before the picks rewrite the URL
    const any = (p) => !!(p.team.length || p.repo.length || p.sec.length || p.kind.length || p.find);
    rail = any(fromUrl) ? fromUrl : AO.railPicks(store.get("inboxpicks", ""));
    const save = (push) => {
      const q = AO.railQuery(rail);
      store.set("inboxpicks", q);
      const url = location.pathname + q;
      if (url !== location.pathname + location.search) history[push ? "pushState" : "replaceState"](null, "", url);
    };
    save(false);
    f.value = rail.find;
    f.addEventListener("input", () => { rail.find = f.value.trim(); save(false); inboxFilter(); });
    window.addEventListener("popstate", () => { rail = AO.railPicks(location.search); f.value = rail.find; store.set("inboxpicks", AO.railQuery(rail)); inboxFilter(); });
    const toggle = (group, value) => {
      const on = rail[group].includes(value);
      rail[group] = on ? rail[group].filter((v) => v !== value) : [...rail[group], value];
      save(true); inboxFilter();
    };
    document.addEventListener("click", (e) => {
      const line = e.target.closest(".rail .railline, .railchips .railline");
      if (line) { e.preventDefault(); return toggle(line.dataset.group, line.dataset.value); }
      // the row's team badge is the same press as the rail's line for its team
      const b = e.target.closest(".mailrow .badge.team");
      if (b) { e.preventDefault(); return toggle("team", b.dataset.team || "none"); }
    });
    // §4.5 screen 6 *The message page* (TD-136): a mail row's text, and its *whole entry ›* link,
    // open the entry's page — carrying the list's picks for Back, and the list's order as filtered
    // for `j` / `k` there (this tab's own memory, `sessionStorage`)
    document.addEventListener("click", (e) => {
      const link = e.target.closest(".inboxpage .mailrow a.pagelink");
      const body = !link && e.target.closest(".inboxpage .mailrow[data-page] .body, .inboxpage .mailrow[data-page] > .subj");
      if (!link && !body) return;
      if (body && (e.target.closest("a, summary, button") || String(window.getSelection ? window.getSelection() : "").trim())) return;
      if (link && (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) return;  // a new tab is the browser's
      e.preventDefault();
      AO.openEntry(e.target.closest(".mailrow").dataset.msg);
    });
    $("#railclear").addEventListener("click", () => {
      rail = AO.railPicks(""); f.value = ""; save(true); inboxFilter();
    });
    // §4.5 screen 6 *Narrow* (TD-137): **Filters ▾** opens the sheet, and the sheet holds the rail
    // itself — moved in while it is open and back when it closes, so there is one set of toggles.
    const sheet = $("#railsheet"), railEl = $("#rail"), home = railEl && railEl.parentElement;
    if (sheet && railEl && home) {
      $("#railsheetbtn").addEventListener("click", () => { $("#railsheetbody").appendChild(railEl); sheet.showModal(); });
      $("#railsheetdone").addEventListener("click", () => sheet.close());
      sheet.addEventListener("close", () => { home.insertBefore(railEl, home.firstChild); });
      // widened past the breakpoint with the sheet open: the rail belongs beside the column again
      const wide = window.matchMedia ? window.matchMedia("(min-width: 721px)") : null;
      if (wide && wide.addEventListener) wide.addEventListener("change", (m) => { if (m.matches && sheet.open) sheet.close(); });
    }
    AO.dismissOnScreen($("#dismissall"), "#rows-fyi .mailrow", "nothing in FYI to dismiss", AO.DISMISS_ASK.fyi, refreshInbox);
    AO.dismissOnScreen($("#dismissanswered"), "#rows-answered .mailrow", "no answers on screen to dismiss", AO.DISMISS_ASK.answered, refreshInbox);
    AO.refreshInboxPage = refreshInbox;
    inboxFilter();
    // back from an entry's page: the list rings the row it came from (`#<id>`)
    const from = location.hash.slice(1);
    const row = from && $$(".inboxpage .mailrow").find((r) => r.dataset.msg === from && !r.hidden);
    if (row) { row.focus({ preventScroll: true }); row.scrollIntoView({ block: "center" }); }
    if (landing) landOn(landing);
    refreshInbox();
    // the kept rows' Inbox part moved (§4.5 *Two revisions*, TD-3262): read again on `inbox`, never on `rev` alone
    const onRows = AO.rowsMoved("inbox");
    connectEvents((ev) => { if (onRows(ev)) refreshInbox(); }, "light=1");
  };

  // design §4.5 *no silent failure path* / TD-029: **the terminal's two client rules, kept pure**,
  // for the reason `maySwapSection` below is — a rule that lives inside a closure is a rule no test
  // can reach, and TD-029's entry said for nine days that its client half could not be tested
  // "because it is JavaScript, which this repo has no harness for". The harness is the node probe
  // in `tests/test_ui_inbox.py`; what was missing was something for it to call.
  //
  // **The pane is gone for good.** `closed` or `pane: false` — from the record the page was drawn
  // with, or from a pushed delta, which is authoritative and arrives before any reconnect could.
  AO.paneIsGone = function (s) {
    return !!s && (s.state === "closed" || s.pane === false);
  };
  // **What a closed terminal socket means**, and it is the whole of TD-029's loop: a connection the
  // server accepts and then ends is *not* a working terminal, so the backoff must not reset here —
  // it resets on the first byte of pane output and nowhere else. `4404` is the server saying the
  // pane is gone, which is final and never retried. Everything else retries, with the delay
  // doubling to a ceiling. `opened` is whether the socket ever opened: a 1006 before it did is a
  // handshake that never reached the server, which is a different thing to say to a person.
  // `reason` is the close frame's, when there is one. It is **part of the sentence, so it is part
  // of the rule**: the caller appending it separately is how the two came apart in review — the
  // call site suppressed it for every 1006 where the original suppressed it only for a 1006 the
  // socket never opened. Nothing can reach that difference today (a 1006 is client-synthesised and
  // carries no reason, and this server sends none), which is exactly why it had to be closed here
  // rather than left as a comment.
  // The wheel over the terminal (design §4.6 *The mouse is the browser's*, TD-174): one animation
  // frame's notches, in lines, become one scroll message — `{scroll: up|down, lines: n}` — and the
  // fraction left over waits for the next frame, so a trackpad's small steps add up rather than
  // each scrolling a line. Nothing whole yet is no message.
  AO.wheelStep = function (acc) {
    const n = Math.trunc(acc);
    return { msg: n ? { scroll: n < 0 ? "up" : "down", lines: Math.abs(n) } : null, rest: acc - n };
  };
  // A finger's drag on the terminal (design §4.6 *A finger's drag scrolls it too*, TD-989): `total` is the
  // touch's vertical travel since it started, `sent` the travel already turned into scroll. Nothing while
  // the touch is still inside the 10 px slop and nothing has been sent; then all of `total - sent`, so the
  // first 10 px count once and nothing twice. The caller divides `add` by the cell height and negates it
  // into the wheel's accumulator: the content follows the finger, a drag down is `up`.
  AO.TOUCH_SLOP = 10;
  AO.touchStep = function (total, sent) {
    if (!sent && Math.abs(total) < AO.TOUCH_SLOP) return { add: 0, sent: 0 };
    return { add: total - sent, sent: total };
  };
  // …locked to the axis on which it first travels the slop (§4.6, TD-1919): `"x"` sets the box's `scrollLeft`, `"y"`
  // scrolls; null while it has moved less than the slop on either axis, so it is still a tap
  AO.touchAxis = function (dx, dy) {
    if (Math.abs(dx) < AO.TOUCH_SLOP && Math.abs(dy) < AO.TOUCH_SLOP) return null;
    return Math.abs(dx) > Math.abs(dy) ? "x" : "y";
  };
  // **The terminal draws at the pane's grid, not at its box's** (§4.6 *Attach behaviour with another client present*,
  // TD-1919). The rows a box shows: its `clientHeight` (a sideways scrollbar taken out) less `pad`, over the cell,
  // floored, at least one.
  AO.boxRows = (clientHeight, pad, cell) => Math.max(1, Math.floor((clientHeight - pad) / (cell || 16)));
  // the box's `scrollTop` for a run starting at `top`: row r sits `gapTop` (the terminal's own top border, the gap)
  // plus r cells down, so a run below the top row starts at its row, never a part of the row above; the top row shows
  // the gap above it
  AO.viewScroll = (top, cell, gapTop) => (top > 0 ? Math.round(top * (cell || 16) + (gapTop || 0)) : 0);
  // the first row shown when no keep stands: the box-height run ending at the lower of the cursor's row and the last
  // row with any text on it, a run that would start above the top row starting at it and one that would leave the
  // cursor's row above it starting at that row
  AO.viewStart = function (cursor, lastText, shown, rows) {
    if (shown >= rows) return 0;
    const start = Math.min(Math.max(cursor, lastText) - shown + 1, cursor);
    return Math.max(0, Math.min(start, rows - shown));
  };
  // a page (Shift+PageUp, Shift+PageDown, a wheel event in pages): the box's rows less one, at least one, while the
  // box is shorter than the grid; null where it is not, a bare page tmux takes as the pane's height
  AO.pageRows = (shown, rows) => (shown < rows ? Math.max(1, shown - 1) : null);
  // The view's keep (§4.6): from the view's own move, a sent `scroll` or a landed jump until a typed key, a box change,
  // a `grid` frame or a change of the cursor's row, the view keeps the rows it had. A change of the cursor's row counts
  // once the same new row reads on two frames running, or on a frame with no pane byte since the last, against the
  // row read settled the same way once the keep starts (never refreshed within it); until one settles no change of
  // the cursor's row releases it. A landed jump starts it anew with the answer's cursor as its settled row. Pure.
  AO.viewKeep = function () {
    let keep = false, top = 0, base = null, last = null;
    const k = {
      keeping: () => keep,
      top: () => top,
      release() { keep = false; base = null; last = null; },
      // one animation frame: `cursor` the cursor's row, `bytes` whether a pane byte came since the last frame, `auto`
      // the start with no keep (`AO.viewStart`), `maxStart` the grid's last box-height run's; the start to show
      frame(cursor, bytes, auto, maxStart) {
        if (keep) {
          const settled = cursor === last || !bytes;
          if (base === null) { if (settled) base = cursor; } else if (settled && cursor !== base) k.release();
          last = cursor;
        }
        if (!keep) top = auto;
        top = Math.max(0, Math.min(top, maxStart));
        return top;
      },
      // whether another frame must read the cursor's row for the keep to settle or release
      unsettled: (cursor) => keep && (base === null || cursor !== base),
      // the wheel's, a drag's or a page's `n` rows, negative upward: first within the grid, upward as far as its top
      // row and downward as far as `auto`, the run it would show; `{dir, lines}` the rest, sent as `scroll`, or null.
      // A downward move while no keep stands sends its lines and starts none; any other starts one.
      move(n, auto) {
        if (!n) return null;
        if (n < 0) {
          const take = Math.min(-n, top);
          top -= take;
          if (!keep) { keep = true; base = null; last = null; }
          return -n - take ? { dir: "up", lines: -n - take } : null;
        }
        const take = keep ? Math.min(n, Math.max(0, auto - top)) : 0;
        top += take;
        return n - take ? { dir: "down", lines: n - take } : null;
      },
      // a jump's answer: the landed row at the top shown (no lower than `maxStart` allows), the keep anew
      land(row, cursor, maxStart) {
        keep = true; base = cursor; last = cursor;
        top = Math.max(0, Math.min(row, maxStart));
        return top;
      },
    };
    return k;
  };
  // **One helper measures** (§4.6 *Fit to window*): `.termbox`'s rendered size less its padding and borders (and the
  // terminal's own border, the gap), whether or not its sideways scrollbar shows, over the
  // renderer's CSS cell, each floored. `rect` the box's `getBoundingClientRect()`, `edges` `{x, y}` the pixels to
  // take out each way, `cell` `{width, height}`; null where the box has no size or the cell is not known.
  AO.gridOf = function (rect, edges, cell) {
    if (!rect || !cell || !(cell.width > 0) || !(cell.height > 0)) return null;
    const cols = Math.floor((rect.width - edges.x) / cell.width), rows = Math.floor((rect.height - edges.y) / cell.height);
    return Number.isFinite(cols) && Number.isFinite(rows) && cols > 0 && rows > 0 ? [cols, rows] : null;
  };
  // the bridge's bounds, `person.terminal.grid`'s (§5): columns 20–500, rows 5–200
  AO.GRID_BOUNDS = [[20, 500], [5, 200]];
  AO.gridFits = (g) => !!g && g[0] >= AO.GRID_BOUNDS[0][0] && g[0] <= AO.GRID_BOUNDS[0][1]
    && g[1] >= AO.GRID_BOUNDS[1][0] && g[1] <= AO.GRID_BOUNDS[1][1];
  // **Fit to window** (§4.6 *Fit to window*, §4.5a, TD-1948): the note for a grid outside the bridge's bounds, or null
  AO.fitRefused = (g) => {
    if (!g || AO.gridFits(g)) return null;
    const small = g[0] < AO.GRID_BOUNDS[0][0] || g[1] < AO.GRID_BOUNDS[1][0];
    return `not fitted — this box is too ${small ? "small" : "large"}`;
  };
  AO.sameGrid = (a, b) => !!a && !!b && a[0] === b[0] && a[1] === b[1];
  // the pane is quiet: a record with no agent always; one with an agent `idle`, nothing of its own running (the
  // view's `own_work` empty, §4.2 *Working on its own*) and no pane byte for two seconds — any other state waits
  AO.FIT_QUIET = 2000;
  AO.FIT_LIMIT = 5 * 60 * 1000;
  AO.FIT_ANSWER = 10000;
  AO.fitQuiet = (v, lastByte, now) => !!v && (v.agent === false
    || (v.state === "idle" && !v.own_work && (lastByte == null || now - lastByte >= AO.FIT_QUIET)));
  // One moment of a waiting fit: `w` the wait (`since`, when it was pressed), `c` what the page reads now —
  // `v` the record, `lastByte`, `now`, `hidden` (the page), `box` (`AO.boxGrid()`, null with no size or no finite
  // proposal), `pane` (the terminal's grid). `{do: "wait"}`, `{do: "send", grid}`, or `{do: "end", note}` (a null
  // note ends it quietly: the box became the pane's, another browser's fit or the window resized back).
  AO.fitStep = (w, c) => {
    if (c.now - w.since >= AO.FIT_LIMIT) return { do: "end", note: "not fitted — the session stayed busy" };
    if (c.hidden || !c.box) return { do: "wait" };  // held until visible with a size; the five minutes still count
    if (AO.sameGrid(c.box, c.pane)) return { do: "end", note: null };
    const refused = AO.fitRefused(c.box);
    if (refused) return { do: "end", note: refused };
    if (!AO.fitQuiet(c.v, c.lastByte, c.now)) return { do: "wait" };
    return { do: "send", grid: c.box };
  };
  // its `title` (§4.5a **Fit to window**), the two grids the live ones
  AO.fitTitle = (pane, box) => `give the pane this window's size (pane ${pane[0]} × ${pane[1]}, window ${box ? `${box[0]} × ${box[1]}` : "—"}) — waits until the session is idle; a smaller size can repeat or drop the last lines of the history`;
  // the pinch's note (§4.5a **a pinch**): the size, the box's columns at it and the pane's
  AO.pinchSays = (size, box, paneCols) => (box ? `${size} px · ${box[0]} of ${paneCols} columns` : `${size} px · ${paneCols} columns`);
  // **The press's hold** (§4.6 *Fit to window*, TD-1948): on a phone, or a wide page on a coarse pointer, a press
  // blurs any focused field, closes the sheet and keeps the box's pixels at the first frame at which its height has
  // not changed for `HOLD_STEADY` with nothing editable focused — counted from the press when nothing was focused,
  // else from the first `visualViewport` `resize` after the blur. One second (`HOLD_LIMIT`) bounds the wait for that
  // `resize` (none, and nothing focused: the box as it is), and one second from it bounds the hold; a field focused
  // when either passes takes the fallback (the pixels kept before). A `resize` whose `scale` differs from the last
  // one's is a zoom, never the keyboard's fall. `AO.holdStart` makes the hold; `AO.holdStep(h, c)` is one moment of
  // it — `c.ev` `"frame"` or `"resize"`, `now`, `height` (the box's), `editing`, `scale` — `{do: "wait"}`,
  // `{do: "keep"}` or `{do: "fallback"}`.
  AO.HOLD_STEADY = 100;
  AO.HOLD_LIMIT = 1000;
  AO.holdStart = (now, focused, height, scale) => ({ since: now, base: focused ? null : now, steadyAt: now, lastH: height, scale });
  AO.holdStep = (h, c) => {
    if (c.ev === "resize") {
      if (c.scale !== h.scale) { h.scale = c.scale; return { do: "wait" }; }  // a zoom
      if (h.base == null) { h.base = c.now; h.steadyAt = c.now; h.lastH = c.height; }
      return { do: "wait" };
    }
    if (h.base == null) {  // a field was focused: waiting for the keyboard's fall
      if (c.now - h.since < AO.HOLD_LIMIT) return { do: "wait" };
      return { do: c.editing ? "fallback" : "keep" };
    }
    if (c.height !== h.lastH) { h.lastH = c.height; h.steadyAt = c.now; }
    if (!c.editing && c.now - h.steadyAt >= AO.HOLD_STEADY) return { do: "keep" };
    return c.now - h.base >= AO.HOLD_LIMIT ? { do: "fallback" } : { do: "wait" };
  };
  AO.FIT_TURNED = "not fitted — the screen changed, press again";
  AO.FIT_NO_BOX = "put the keyboard down, then press again";
  // The soft-key row (design §4.5a **Focus pane: soft-key row**, TD-990): a key's name to the bytes xterm.js
  // sends for it — an arrow `ESC [ A`–`D`, or `ESC O A`–`D` while the program has set application cursor
  // keys; null for a name the row does not have
  AO.softKey = function (name, appCursor) {
    const arrow = { Up: "A", Down: "B", Right: "C", Left: "D" }[name];
    if (arrow) return (appCursor ? "\x1bO" : "\x1b[") + arrow;
    if (/^[1-9]$/.test(name)) return name;
    return { Tab: "\t", Esc: "\x1b", Enter: "\r", BackTab: "\x1b[Z" }[name] || null;  // ⇧tab: Claude Code's mode cycle
  };
  // **ctrl** (§4.5a *soft-key row*, TD-1300): latched for the next key — a key of the bar, or the first character of
  // the next `onData` from the phone's keyboard, the rest sent as typed — which goes as its control byte (a letter
  // `0x01`–`0x1a`, `[` Esc; anything else as it is) and clears the latch; a 500 ms press locks it until it is pressed
  // again. `tap()` and `hold()` are the presses, `apply(data)` the next data. xterm.js's own replies on `onData` (a
  // focus report, a cursor or device report) are no key and leave the latch. Pure, for a test.
  // **1–9** turns the row to its digit page, `1`–`9` and `‹`, and `‹` turns it back: the page is the row's `digits` class
  AO.softPage = (row, page) => row.classList.toggle("digits", page === "digits");
  AO.CTRL_HOLD = 500;
  // what xterm.js says on `onData` of itself, never a key: a CSI reply whole (a focus report, a cursor, device or
  // window report, DECRQM's `CSI ? Ps ; Pm $ y`), an OSC or a DCS one. xterm.js gives no hook that tells them from
  // typing, so they are read by shape; a bar arrow (`CSI A`) is one too, and leaves the latch standing
  AO.TERM_REPLY = /^\x1b(?:\[[?>=]?[\d;$]*[a-zA-Z]|[\]P][\s\S]*(?:\x07|\x1b\\))$/;
  AO.ctrlByte = (c) => (/^[a-z]$/i.test(c) ? String.fromCharCode(c.toUpperCase().charCodeAt(0) - 64) : c === "[" ? "\x1b" : c);
  AO.ctrlLatch = function () {
    let state = "off";  // off | latched | locked
    return {
      state: () => state,
      tap() { state = state === "off" ? "latched" : "off"; },
      hold() { state = state === "locked" ? "off" : "locked"; },
      apply(data) {
        const d = String(data);
        if (state === "off" || !d || AO.TERM_REPLY.test(d)) return d;
        if (state === "latched") state = "off";
        return AO.ctrlByte(d[0]) + d.slice(1);
      },
    };
  };
  // **The drag pad** (§4.5a *soft-key row*, TD-1300): a press sends nothing; a slide 16 px from where the finger went
  // down sends the arrow of its main direction, and while the finger stays held away it repeats — every 150 ms, every
  // 60 ms once 64 px out — until it lifts or comes back within 16 px (Termius's and iSH's arrow pad). `send(name)` is
  // handed `Up`, `Down`, `Left` or `Right`; `timers` stands in for setTimeout. Pure, for a test.
  AO.PAD_START = 16; AO.PAD_FAR = 64; AO.PAD_SLOW = 150; AO.PAD_FAST = 60;
  AO.padStep = function (dx, dy) {
    const d = Math.max(Math.abs(dx), Math.abs(dy));
    if (d < AO.PAD_START) return null;
    const dir = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "Right" : "Left") : (dy > 0 ? "Down" : "Up");
    return { dir, far: d >= AO.PAD_FAR };
  };
  AO.dragPad = function (send, timers) {
    const t = timers || { set: (f, ms) => setTimeout(f, ms), clear: (h) => clearTimeout(h) };
    let o = null, dir = null, far = false, timer = null;
    const stop = () => { if (timer != null) t.clear(timer); timer = null; dir = null; };
    const tick = () => { send(dir); timer = t.set(tick, far ? AO.PAD_FAST : AO.PAD_SLOW); };
    return {
      down(x, y) { stop(); o = { x, y }; },
      move(x, y) {
        if (!o) return;
        const s = AO.padStep(x - o.x, y - o.y);
        if (!s) { stop(); return; }
        const quicker = s.far && !far;
        far = s.far;
        if (s.dir !== dir) { stop(); dir = s.dir; tick(); }
        else if (quicker) { t.clear(timer); timer = t.set(tick, AO.PAD_FAST); }  // out past 64 px: the next in 60 ms
      },
      up() { o = null; stop(); },
    };
  };
  // ...and whether it is drawn: where the terminal takes keys — neither ended nor unattended, the page
  // with a terminal (`paneGone` false). Its own state: never read from `readOnly`, which an attach resets
  AO.softShown = (v, paneGone) => !!v && !v.unattended && !AO.ended(v) && !paneGone;
  AO.termClose = function (code, opened, delay, reason) {
    if (code === 4404) return { retry: false, final: true, delay, why: "no terminal for this session" };
    if (code === 1006 && !opened) {
      const why = "websocket handshake failed (code 1006) — does your route to the UI pass websockets? ssh -L does";
      return { retry: true, final: false, delay: Math.min(delay * 2, 10000), why };
    }
    const why = `closed (code ${code}${reason ? ", " + reason : ""})`;
    return { retry: true, final: false, delay: Math.min(delay * 2, 10000), why };
  };

  // The **restarted** chip goes when `RESTART_WINDOW` passes its newest entry (§4.5a, TD-487), whether or
  // not a delta re-draws its card: each carries the instant as `data-until`, and a minute's look hides
  // the ones past it. The next render, which derives it again, agrees.
  AO.restartedExpired = function (until, now) {
    const t = Date.parse(until || "");
    return Number.isFinite(t) && now >= t;
  };
  setInterval(() => {
    const now = Date.now();
    document.querySelectorAll(".badge.restarted[data-until]").forEach((b) => {
      if (AO.restartedExpired(b.dataset.until, now)) b.classList.add("hidden");
    });
  }, 60000);

  // **The terminal mark** (design §4.6 *Reconnect contract*, *Attach behaviour with another client
  // present*; §4.5a; TD-474, TD-480): what the Focus terminal is doing, one mark at a time, in this
  // order — the socket closed with a retry pending, past a three-second grace (`retryAt`: when the
  // retry was scheduled, cleared by the next pane byte); a `working` session whose pane has drawn nothing
  // for thirty seconds on an open socket (`lastByte`, counted up each second; never on `idle`, where
  // silence is normal). Null when none holds. No client sizes a pinned window, so no mark says one did (TD-1919);
  // *fitting when idle…* takes its place while a **Fit to window** waits (`fitting`, no grace; TD-1948).
  AO.TERM_GRACE = 3000;
  AO.TERM_SILENT = 30000;
  AO.termMark = function (st, now) {
    if (st.retryAt != null && now - st.retryAt >= AO.TERM_GRACE) {
      return { kind: "reconnecting", text: "reconnecting…", title: "the terminal socket dropped and retries on its own — reload if it stays" };
    }
    if (st.fitting) {
      return { kind: "fitting", text: "fitting when idle…", title: "Fit to window waits for the pane to be quiet, so the tool is not made to repaint while it draws — press it again to cancel" };
    }
    if (st.open && st.state === "working" && st.lastByte != null && now - st.lastByte >= AO.TERM_SILENT) {
      const n = Math.floor((now - st.lastByte) / 1000);
      return { kind: "silent", text: `no output for ${n}s`, title: "the session reads working and the pane has drawn nothing — Transcript or `ao tail` say whether it is thinking or stuck" };
    }
    return null;
  };

  // **The disconnect card** (design §4.6 *The disconnect card*, §4.5a; TD-923): while the mark reads
  // *reconnecting…*, the spend the page last held. `held` is what `AO.dropRead` kept under
  // `ao.drop.<id>`: the Spend readings (`team` and `all`, each `day` and `week`), the chips' usage per
  // account, and `at`, when they were read. A row's figures are its seats' summed by `unit`, so a
  // subscription's `≈$` and a metered profile's `$` stay two figures where the Spend page folds a mixed
  // sum to `≈$`; *unweighed* tokens beside, as the page draws them (`figure` in spend.py); every kind of
  // token summed, the kinds on the hover. A reading the page never got is *no reading*.
  AO.DROP_KINDS = [["input", "input"], ["output", "output"], ["cache_read", "cache read"], ["cache_write", "cache write"]];
  AO.dropSum = function (reading, keep) {
    if (!reading || !Array.isArray(reading.seats)) return null;
    const out = { money: {}, unweighed: 0, tokens: {} };
    for (const [k] of AO.DROP_KINDS) out.tokens[k] = 0;
    for (const s of reading.seats) {
      if (!s || typeof s !== "object" || (keep && !keep(s))) continue;
      const unit = s.unit === "$" ? "$" : "≈$", fig = Number(s.figure) || 0;
      out.money[unit] = (out.money[unit] || 0) + fig;  // a unit with nothing spent still says which it is
      out.unweighed += Number(s.unweighed_tokens) || 0;
      const t = s.tokens && typeof s.tokens === "object" ? s.tokens : {};
      for (const [k] of AO.DROP_KINDS) out.tokens[k] += Number(t[k]) || 0;
    }
    return out;
  };
  // A sum as the card writes it: `{money, tok, kinds}`, or null for *no reading*.
  AO.dropSays = function (sum) {
    if (!sum) return null;
    const cash = (unit, v) => unit + Number(v).toLocaleString("en-US", Math.abs(v) >= 100
      ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const parts = ["≈$", "$"].filter((u) => sum.money[u]).map((u) => cash(u, sum.money[u]));
    let money = parts.join(" · ");
    if (sum.unweighed) money = parts.length ? `${money} + ${tokShort(sum.unweighed)} tok unweighed` : `unweighed · ${tokShort(sum.unweighed)} tok`;
    // nothing spent: a zero in the scope's own unit (a metered profile's `$0.00`), `≈$` where it has no seat
    if (!money) money = cash("$" in sum.money && !("≈$" in sum.money) ? "$" : "≈$", 0);
    const total = AO.DROP_KINDS.reduce((n, [k]) => n + sum.tokens[k], 0);
    const kinds = AO.DROP_KINDS.map(([k, word]) => `${word} ${sum.tokens[k].toLocaleString("en-US")}`).join(" · ");
    return { money, tok: `${tokShort(total)} tok`, kinds };
  };
  AO.dropCard = function (held, id, team, now) {
    held = held && typeof held === "object" ? held : {};
    now = typeof now === "number" ? now : Date.now();
    const read = (scope, w) => ((held[scope] || {})[w]) || null;
    const mine = (s) => Array.isArray(s.records) && s.records.includes(id);
    const row = (label, scope, keep) => ({
      label,
      day: AO.dropSays(AO.dropSum(read(scope, "day"), keep)),
      week: AO.dropSays(AO.dropSum(read(scope, "week"), keep)),
    });
    const rows = [row("this session", team ? "team" : "all", mine)];
    if (team) rows.push(row(`team ${team}`, "team", null));
    rows.push(row("all teams", "all", null));
    // the account's windows as the chip's hover reads them: label, percentage and reset, one a line
    const usage = held.usage && typeof held.usage === "object" ? held.usage : {};
    const names = Object.keys(usage), windows = [];
    for (const name of names) {
      const ws = Array.isArray((usage[name] || {}).windows) ? usage[name].windows : [];
      for (const w of ws) {
        if (!w || typeof w !== "object" || !w.label) continue;
        let line = names.length > 1 ? `${name} · ${w.label}` : String(w.label);
        if (Number.isFinite(w.pct)) line += ` ${w.pct}%`;
        const r = instant(w.resets);
        if (r !== null) {
          const d = new Date(r), pad = (n) => String(n).padStart(2, "0");
          line += ` · resets ${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getDay()]} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
        }
        windows.push(line);
      }
    }
    const at = Number.isFinite(held.at) ? usageClock(held.at, now) : null;
    return { rows, windows, asof: at };
  };
  // The reading the card draws, taken at the Focus's load and at each reconnect's open — never while
  // the link is down — and kept in `sessionStorage` under the session's id, so the page the one reload
  // brings back draws it before its attach answers. A seat keeps only what the card sums.
  const dropKey = (id) => `ao.drop.${id}`;
  AO.dropHeld = function (id) {
    try { const h = JSON.parse(sessionStorage.getItem(dropKey(id)) || "null"); return h && typeof h === "object" ? h : null; } catch (e) { return null; }
  };
  const dropKeep = (id, held) => { try { sessionStorage.setItem(dropKey(id), JSON.stringify(held)); } catch (e) { /* no storage: the card reads no reading after a reload */ } };
  function chipUsage() {
    const out = {};
    for (const el of document.querySelectorAll("#usagechip [data-usage]")) {
      try { out[el.dataset.account] = JSON.parse(el.dataset.usage); } catch (e) { /* a chip with no reading */ }
    }
    return out;
  }
  AO.dropUsage = function (id) { const h = AO.dropHeld(id) || {}; h.usage = chipUsage(); dropKeep(id, h); };
  AO.DROP_FRESH = 30e3;  // a reading this young is not taken again: a socket that opens and ends retries often
  AO.dropRead = function (id, team, now) {
    now = typeof now === "number" ? now : Date.now();
    const was = AO.dropHeld(id);
    if (was && Number.isFinite(was.at) && now - was.at < AO.DROP_FRESH) return Promise.resolve(was);
    const got = {};
    const one = (scope, t, w) => fetch(`/api/spend?window=${w}&top=all${t ? `&team=${encodeURIComponent(t)}` : ""}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((j) => {
        if (!j || !Array.isArray(j.seats)) return;
        const seats = j.seats.filter((s) => s && typeof s === "object")
          .map((s) => ({ records: s.records, unit: s.unit, figure: s.figure, unweighed_tokens: s.unweighed_tokens, tokens: s.tokens }));
        (got[scope] = got[scope] || {})[w] = { seats };
      })
      .catch(() => { /* this one stays as the page last held it */ });
    const reads = [];
    for (const w of ["day", "week"]) {
      if (team) reads.push(one("team", team, w));
      reads.push(one("all", "", w));
    }
    return Promise.all(reads).then(() => {
      const h = AO.dropHeld(id) || {};
      for (const scope of Object.keys(got)) h[scope] = { ...(h[scope] || {}), ...got[scope] };
      if (Object.keys(got).length) h.at = now;
      h.usage = chipUsage();
      dropKeep(id, h);
      return h;
    });
  };

  // **The ending card** (design §4.5 *The Focus screen's anatomy* item 3, §4.5a **ending card**; TD-964, built by
  // TD-1406): what an ended session cost, from one reading, the `seats` reading's `record` pick (`/api/spend?record=`),
  // in the disconnect card's money-and-tokens rule (`AO.dropSays`: `≈$` and `$` apart, *unweighed* beside, every kind
  // of token summed with the kinds on hover). `reading` is that reply, or null where the page never got it; `v` the
  // record as drawn; `at` when it was read. Null where the card is not drawn: a live record, or one with no agent.
  AO.END_TOP = 5;
  AO.endCard = function (reading, v, at, now) {
    if (!v || !AO.ended(v) || v.agent === false) return null;
    now = typeof now === "number" ? now : Date.now();
    const asof = Number.isFinite(at) ? usageClock(at, now) : null;
    const days = reading && Array.isArray(reading.days) ? reading.days : [];
    const whole = reading && reading.whole && typeof reading.whole === "object" ? reading.whole : null;
    if (!whole || !days.length) return { none: true, asof };
    const says = AO.dropSays({ money: reading.money && typeof reading.money === "object" ? reading.money : {},
      unweighed: Number(whole.unweighed_tokens) || 0,
      tokens: Object.fromEntries(AO.DROP_KINDS.map(([k]) => [k, Number((whole.tokens || {})[k]) || 0])) });
    const total = AO.DROP_KINDS.reduce((n, [k]) => n + (Number((whole.tokens || {})[k]) || 0), 0);
    const turns = Number(whole.turns) || 0;
    const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const fd = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(reading.first_day || ""));
    const since = fd ? `${MON[Number(fd[2]) - 1]} ${Number(fd[3])}` : "";
    // this run's length: the record's start to its ending's time (the exit's, else the close's)
    const pad = (n) => String(n).padStart(2, "0"), hm = (t) => { const d = new Date(t); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
    const from = instant(v.started || v.created), to = instant((v.ended && v.ended.at) || v.closed_at);
    let run = "";
    if (from !== null && to !== null && to >= from) {
      const mins = Math.round((to - from) / 60000), h = Math.floor(mins / 60);
      run = `this run ${hm(from)} to ${hm(to)} (${h ? `${h}h ${mins % 60}m` : `${mins}m`})`;
    }
    const unit = whole.unit === "$" ? "$" : "≈$";
    const cash = (x) => unit + Number(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const refs = (Array.isArray(reading.refs) ? reading.refs : []).filter((r) => r && r.ref).slice(0, AO.END_TOP);
    const between = Number(whole.between) || 0;
    const top = Math.max(0, between, ...refs.map((r) => Number(r.figure) || 0));
    const bar = (f) => (top ? Math.round((Number(f) || 0) / top * 100) : 0);
    const entries = refs.map((r) => ({ ref: String(r.ref), figure: cash(r.figure), pct: bar(r.figure) }));
    if (between > 0) entries.push({ ref: "between entries", between: true, figure: cash(between), pct: bar(between) });
    return {
      money: says.money, since, tok: `${tokShort(total)} tokens`, kinds: says.kinds,
      turns: `${turns.toLocaleString("en-US")} turn${turns === 1 ? "" : "s"}`, run, entries, asof,
    };
  };
  // the one read, when the page draws the ending and on a reload — never polled
  AO.endRead = function (id) {
    return fetch(`/api/spend?record=${encodeURIComponent(id)}`)
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null);
  };

  // Deny's optional reason (design §4.5a, TD-117): one line beside Deny that goes back with the
  // refusal through the hook, for the session to read. Never required, so an empty box is a bare
  // Deny — the body carries no `reason` at all rather than an empty one.
  AO.denyBody = function (value) {
    const why = (value || "").trim();
    return why ? { reason: why } : {};
  };
  // The card, the Focus header and an Inbox row are redrawn from pushed deltas and polls, and a
  // redraw must not take a half-typed reason from under the person: read the boxes before it, put them back after
  // it — by the permission's `call` where the box carries one (a Queue card's and a card page's, TD-1808), else by
  // session id. A permission no longer drawn takes its words with it.
  const denyKey = (i) => i.dataset.call || i.dataset.id;
  AO.denyWhys = function (root) {
    const kept = {};
    if (!root) return kept;
    root.querySelectorAll("input.denywhy").forEach((i) => {
      if (i.value || i === document.activeElement) kept[denyKey(i)] = { value: i.value, focused: i === document.activeElement };
    });
    return kept;
  };
  // The team summary is swapped whole on every delta (TD-176 slice 3), and a scrolled list in it —
  // the Doing feed — would snap back to the top each time (TD-205). Read each `data-keep-scroll`
  // box's position before the swap, by its name; one at the top is not kept, so it stays at the
  // top where the newest rows land.
  AO.scrolls = function (root) {
    const kept = {};
    if (!root) return kept;
    root.querySelectorAll("[data-keep-scroll]").forEach((el) => { if (el.scrollTop > 0) kept[el.dataset.keepScroll] = el.scrollTop; });
    return kept;
  };
  // Put `node` at child index `i` of `parent`, and leave it alone when it is there already. Every
  // delta re-orders the Org's sections and cards; appending each one detached it even when it had
  // not moved, and the node the page's scroll anchoring holds on to went with it (TD-224).
  AO.placeAt = function (parent, node, i) {
    const at = parent.children[i] || null;
    if (at !== node) parent.insertBefore(node, at);
  };
  AO.restoreScrolls = function (root, kept) {
    if (!root || !kept) return;
    root.querySelectorAll("[data-keep-scroll]").forEach((el) => {
      const top = kept[el.dataset.keepScroll];
      if (top) el.scrollTop = top;
    });
  };
  // §4.5a *Inbox row: orphaned question* (TD-216): a refused write is drawn on the row, which stays
  // — so the words are carried across the poll's swap, by the row's entry id, as a Deny reason is
  AO.rowErrs = function (root) {
    const kept = {};
    if (root) root.querySelectorAll(".rowerr:not([hidden]), .qpress.qp-err").forEach((el) => {
      const row = el.closest(".mailrow"), m = row && row.dataset.msg;
      // the home's: the rows draw it again, and a line drawn from it (`data-held`) is never kept as the page's own
      if (el.dataset.op || el.dataset.held || (row && row.querySelector(".rowerr[data-op]"))) return;
      if (m) kept[m] = AO.pressErrs[m] || AO.pressErr(el.dataset.words || el.textContent, el.dataset.sent === "1", "");
    });
    return kept;
  };
  AO.restoreRowErrs = function (root, kept) {
    AO.drawOpBy(root);
    // a press still in flight: its row stays out, or stays pending, whatever the swap drew (TD-340)
    // a rule 4 press (TD-1321): drawn again on the fresh row while it is out and for a minute after its answer,
    // until a row draws the result from the board; an expired entry is let go
    if (root) root.querySelectorAll(".mailrow[data-msg]").forEach((r) => {
      const m = r.dataset.msg, f = AO.inflight[m];
      if (f && f.until && Date.now() > f.until) { delete AO.inflight[m]; return; }
      if (!f) return;
      if (f.kind === "said") return;  // a sent answer: its line is `AO.answersRedraw`'s (TD-3496)
      if (f.kind === "decided" || f.kind === "reply") { if (!AO.redraw(r, f) && f.until) delete AO.inflight[m]; return; }
      if (f.leaves) { AO.qPressDrawn(r); r.remove(); } else AO.markPending(r, f.verb);
    });
    // a Queue card's ⋯ press still out (TD-1321 slice 2): its state word and its ⋯ off, drawn again on the fresh row
    if (root) root.querySelectorAll(".qrow[data-qid], .qhead[data-qid]").forEach((t) => {
      const f = AO.inflight[AO.qKey(t)];
      if (f && f.kind === "qrow") AO.drawQState(t, f.text, true);
    });
    if (root) root.querySelectorAll(".mailrow[data-msg] .rowerr").forEach((el) => {
      const r = el.closest(".mailrow"), msg = r.dataset.msg;
      const mine = AO.pressErrs[msg] || kept[msg];
      if (el.dataset.op && (!mine || mine.op === el.dataset.op)) {
        // the home holds this row's line (TD-3193): the page's own copy gives way to it once the rows carry that
        // operation's line — never an earlier one's or another page's — and it is drawn as the rows say, its *It
        // now reads as above* the rows build's, never the page's
        delete AO.pressErrs[msg];
        AO.drawHeldErr(r, el);
        return;
      }
      const err = mine;  // a refused press, held by the page (TD-340), over any other operation's line the rows carry
      if (!err) return;
      AO.pressErrs[msg] = err;  // one drawn from the row alone is held from here, so a later re-read can mark it
      // the re-read drew the item otherwise than it was pressed: say so, from now until it goes (TD-1843)
      if (err.was && !err.changed && AO.itemSig(r) !== err.was) err.changed = true;
      AO.drawPressErr(r, err);
    });
  };
  AO.restoreDenyWhys = function (root, kept) {
    if (!root) return;
    root.querySelectorAll("input.denywhy").forEach((i) => {
      const k = kept[denyKey(i)];
      if (!k) return;
      i.value = k.value;
      if (k.focused) i.focus();
    });
  };

  // Whether the poll may replace this section's rows now. It may not while the person is inside
  // them: an open Snooze menu would close under the press, and a swap would take the focus of
  // someone tabbing through a row's controls. Neither is worth a few seconds' freshness — the next
  // poll does it, and the count above never waits. Kept pure (element in, boolean out) so the rule
  // is one readable line rather than conditions spread through the swap.
  AO.maySwapSection = function (el, focused) {
    if (!el) return false;
    // a menu the person has opened; an open *details* fold is not one — it is put back after the swap
    if (el.querySelector("details[open]:not(.fold)")) return false;
    return !(focused && focused !== document.body && el.contains(focused));
  };

  // §4.9b: the team header's *answered for you* count runs from the last time the person **opened
  // the group** — here, the newest row on screen while the group is open and the tab is in view.
  function markAnsweredSeen() {
    const sec = $("#sec-answered");
    if (!sec || !sec.open || sec.classList.contains("hidden") || document.visibilityState === "hidden") return;
    let newest = store.get(ANSWERED_SEEN, "");
    $$("#rows-answered .mailrow").forEach((r) => { if ((r.dataset.at || "") > newest) newest = r.dataset.at; });
    if (newest) store.set(ANSWERED_SEEN, newest);
  }

  let inboxDownWait = null, inboxDownLong = false;  // the grace's retry pending; it has fired (TD-372)
  async function refreshInbox() {
    const got = await AO.refreshInboxCount(true);
    const down = $("#agentdown");
    if (down) {
      // the banner the page renders at load, turned on and off by the poll: a host agent that goes
      // away under an open page must not leave its rows looking current (design §4.5)
      // `.hidden` the class, never the attribute: `.warn` sets `display`, which beats the UA's
      // `[hidden]` rule — the trap `.badge[hidden]` is commented for in app.css, and the Org's own
      // banner avoids the same way (review of PR #271)
      // …after the grace (TD-372): a first failed poll asks again in `AO.DOWN_GRACE` and draws
      // nothing, so a promote's restart between two polls never shows it; a banner the page
      // rendered at load is the server's word and stands until a poll succeeds
      const isDown = !!(got && got.agent_down), shown = !down.classList.contains("hidden");
      if (!isDown) { clearTimeout(inboxDownWait); inboxDownWait = null; inboxDownLong = false; }
      else if (!shown && !inboxDownWait && !inboxDownLong) inboxDownWait = setTimeout(() => { inboxDownWait = null; inboxDownLong = true; refreshInbox(); }, AO.DOWN_GRACE);
      if (!isDown || shown || inboxDownLong) {
        down.classList.toggle("hidden", !isDown);
        // the top bar's host dot turns with the banner, as the stream's `drawDown` turns it (TD-2979)
        const dot = $("#hostdot"); if (dot) dot.classList.toggle("down", isDown);
        if (isDown && got.why) $("#agentdownwhy").textContent = got.why;
      }
    }
    // …and nothing else changes while it is down: an empty `html` would blank every section and a
    // `needs` of 0 would claim nothing is waiting, which is precisely what is not known (§4.5)
    if (!got || got.agent_down || !got.html) return;
    // the board reader's note (TD-069 step 3): a board that could not be read is said, not blank
    const bn = $("#boardnote");
    if (bn) { bn.textContent = got.board_note || ""; bn.classList.toggle("hidden", !got.board_note); bn.toggleAttribute("data-rows-loading", !!got.rows_loading); }
    IN_SECS.forEach((k) => {
      const el = $("#rows-" + k);
      // A row that is merely ringed (TD-124) — the focus on the row, not on a control inside it —
      // does not hold the swap back: the ring is put back on the same row, or on the one that took
      // its place when a key's press ended it.
      const on = document.activeElement, ring = on && on.matches && on.matches(".mailrow") && el && el.contains(on) ? on : null;
      if (el && AO.maySwapSection(el, ring ? null : on)) {
        const kept = AO.denyWhys(el), errs = AO.rowErrs(el), at = ring ? $$(".mailrow", el).indexOf(ring) : -1;
        el.innerHTML = got.html[k] || "";
        AO.restoreDenyWhys(el, kept);
        AO.restoreRowErrs(el, errs); AO.remarkPresses(el);
        AO.reopenFolds(el);
        if (landed) $$(".mailrow", el).forEach((r) => r.classList.toggle("landed", r.dataset.msg === landed));
        if (ring) {
          const rows = $$(".mailrow", el), back = rows.find((r) => r.dataset.msg === ring.dataset.msg) || rows[at] || rows[rows.length - 1];
          if (back) back.focus({ preventScroll: true });
        }
      }
    });
    // the board's horizon (TD-220): *Board, coming up*, the fold and the line, put back whole under
    // the same rule as a section — an open *not shown* fold is a `.fold`, reopened after the swap
    const hz = $("#boardhorizon");
    if (hz && typeof got.html.horizon === "string" && AO.maySwapSection(hz, document.activeElement)) {
      const errs = AO.rowErrs(hz);
      hz.innerHTML = got.html.horizon;
      AO.restoreRowErrs(hz, errs); AO.remarkPresses(hz);
      AO.reopenFolds(hz);
    }
    // the ledger's entries that wait on you (TD-368, TD-565): put back whole when they changed, their
    // folds reopened as the person left them, a refused write's words kept, and a ringed row (TD-124)
    // holding nothing back — the ring goes back on the same row, or the one in its place, as a section's
    const lf = $("#ledgerforyou");
    const lon = document.activeElement, lring = lon && lon.matches && lon.matches(".mailrow") && lf && lf.contains(lon) ? lon : null;
    if (lf && AO.maySwapSection(lf, lring ? null : lon)) {
      const errs = AO.rowErrs(lf), at = lring ? $$(".mailrow", lf).indexOf(lring) : -1;
      if (AO.ledgerSwap(lf, got.html.ledger)) {
        AO.restoreRowErrs(lf, errs); AO.remarkPresses(lf);
        AO.reopenFolds(lf);
        if (lring) {
          const rows = $$(".mailrow", lf), back = rows.find((r) => r.dataset.msg === lring.dataset.msg) || rows[at] || rows[rows.length - 1];
          if (back) back.focus({ preventScroll: true });
        }
      }
    }
    // *Later* (TD-565): drawn while it holds a row coming up, a *not shown* fold, a ledger row or a team
    // start row of its own (TD-781)
    const lt = $("#sec-later");
    if (lt) lt.classList.toggle("hidden", !AO.laterHas(lt) && !rail.sec.includes("later"));
    // *Waiting on them* is empty for most people most of the time, so it draws only when it has
    // something — like the snoozed box (§4.5a **Inbox section: Waiting on them**).
    const w = $("#sec-waiting");
    if (w) w.classList.toggle("hidden", !(got.sections && (got.sections.waiting || []).length) && !rail.sec.includes("waiting"));
    // *Answered for you* (§4.9b) the same way: most teams have no techlead, and an empty heading
    // there would be a section that is never anything
    const a = $("#sec-answered");
    if (a) a.classList.toggle("hidden", !(got.sections && (got.sections.answered || []).length) && !rail.sec.includes("answered"));
    // its **Dismiss all** is drawn only while the group holds a row — a rail pick draws the heading alone
    const da = $("#dismissanswered");
    if (da) da.hidden = !$$("#rows-answered .mailrow").length;
    // the rail's *Teams* lines come with the rows: a team appears or goes with its mail
    const rt = $("#railteams");
    if (rt && typeof got.html.rail_teams === "string" && !rt.contains(document.activeElement)) rt.innerHTML = got.html.rail_teams;
    // …and its *Repos* lines with the board's rows (TD-741)
    const rr = $("#railrepos");
    if (rr && typeof got.html.rail_repos === "string" && !rr.contains(document.activeElement)) rr.innerHTML = got.html.rail_repos;
    markAnsweredSeen();
    // §4.10 *FYI is counted, quietly*: **FYI opens itself when it holds an entry newer than the newest this
    // browser last saw**, and is otherwise as the person left it — by time, never by its count, which holds still
    // while entries arrive and others age into the archive (TD-2639). That comparison is the browser's own —
    // nothing on an entry and nothing at the home changes, so reading still changes no row. A folded, uncounted
    // FYI is how five notes sat unseen for three days, which is the failure this closes.
    const fyi = $("#sec-fyi");
    if (fyi && got.fyi_n !== null && got.fyi_n !== undefined) {
      // …and the entries that are why: an FYI entry newer than this browser last saw is marked
      // **new** — a mark and never a control, and the browser's own memory, as the fold is:
      // nothing on the entry and nothing at the home changes, so reading still changes no row.
      // A browser that has seen none yet opens nothing, as it marks nothing.
      const seen = store.get("inboxfyiseenat", ""), rowsFyi = $$("#rows-fyi .mailrow");
      let newest = seen;
      rowsFyi.forEach((r) => {
        const at = r.dataset.at || "";
        r.classList.toggle("isnew", !!seen && !!at && at > seen);
        if (at > newest) newest = at;
      });
      if (!!seen && newest > seen) { fyi.open = true; store.set("inboxfyi", true); }
      if (newest) store.set("inboxfyiseenat", newest);
    }
    // FYI's archive line (§4.5a *Inbox: FYI, the archive line*, TD-2639): drawn while the home's count of the
    // entries that left for the archive this week is above 0, on the heading, so it is seen folded
    const arch = $("#archived-fyi");
    if (arch && got.archived_week !== null && got.archived_week !== undefined) {
      const an = got.archived_week || 0;
      arch.hidden = !an;
      $("#archived-fyi-n").textContent = String(an);
    }
    showLocalTimes();
    const sn = got.snoozed_n || 0;
    $("#snoozedbox").hidden = !sn;
    $("#snoozedlabel").textContent = `(${sn})`;
    inboxFilter();
  }
  AO.inboxPoll = refreshInbox;  // the poll as itself, for `tests/test_ui_down_grace.py`'s fake clock (TD-383)

  // design §4.5 screen 6 *The rail* and *Find* (TD-129, built by TD-135). Within a group the picks
  // are OR'd, across groups AND'd, a group with nothing picked means all of it, and the find is a
  // fourth group: every word typed must match, in any order, as a substring of the row's
  // `data-find`. `railCounts` is `app.py`'s `rail_counts` again, over the rows in the DOM — every
  // count is a count of rows on the page now — and a test holds the two to one answer.
  const RAIL_SECS = ["needs", "steering", "waiting", "answered", "later", "fyi"];
  const RAIL_KINDS = ["questions", "steering", "states", "board", "ledger", "notes", "trail"];
  const FIND_EDGE = ",.;:!?()[]{}\"'“”‘’<>";
  let rail = { team: [], repo: [], sec: [], kind: [], find: "" };
  const findOpened = new Set();
  // the Inbox's `?row=<key>` (§4.10 *Told on Telegram*, TD-319 slice 3): a Telegram message's link names
  // its row by the home's key — `<session>|<kind>` for a state row, `work:<team>` for a team with work —
  // and the page's row for it is `data-msg` `<session>:<kind>`, `work:<team>` as it is. Pure, for the tests.
  AO.rowOfKey = function (key) {
    const k = String(key || "").trim();
    if (!k || k.startsWith("work:")) return k;
    const i = k.indexOf("|");
    return i < 0 ? k : `${k.slice(0, i)}:${k.slice(i + 1)}`;
  };
  AO.railPicks = function (search) {
    const q = new URLSearchParams(search || "");
    const lst = (k) => (q.get(k) || "").split(",").map((x) => x.trim()).filter(Boolean);
    return {
      team: lst("team"),
      repo: lst("repo"),
      sec: lst("sec").filter((x) => RAIL_SECS.includes(x)),
      kind: lst("kind").filter((x) => RAIL_KINDS.includes(x)),
      find: (q.get("find") || "").trim(),
    };
  };
  AO.railQuery = function (p) {
    const parts = [];
    ["team", "repo", "sec", "kind"].forEach((k) => { if (p[k].length) parts.push(`${k}=${p[k].map(encodeURIComponent).join(",")}`); });
    if (p.find) parts.push(`find=${encodeURIComponent(p.find)}`);
    return parts.length ? "?" + parts.join("&") : "";
  };
  AO.findWords = function (find) {
    const trim = (w) => { let a = 0, b = w.length; while (a < b && FIND_EDGE.includes(w[a])) a++; while (b > a && FIND_EDGE.includes(w[b - 1])) b--; return w.slice(a, b); };
    return String(find || "").toLowerCase().split(/\s+/).map(trim).filter(Boolean);
  };
  // the board's rows coming up and the fold's (TD-220) sit under *Later* (TD-565), counted and picked with it
  const RAIL_UNDER = { coming: "later", unshown: "later" };
  // the values a row has in a group: a board row's teams are its repo's, and only a board row has a repo (TD-741)
  const railVals = (r, g) => (g === "team" ? r.teams : g === "repo" ? (r.repo ? [r.repo] : []) : g === "sec" ? [RAIL_UNDER[r.section] || r.section] : [r.kind]);
  function railPasses(r, picks, words, skip) {
    for (const g of ["team", "repo", "sec", "kind"]) {
      if (g !== skip && picks[g].length && !railVals(r, g).some((v) => picks[g].includes(v))) return false;
    }
    return words.every((w) => r.find.includes(w));
  }
  // the Director line's pick (§4.9b *The Director filter*, TD-1935): the Teams group's last line, drawn where
  // `director` (the rail's `data-director`, the server's reading) or the URL picks it
  AO.DIRECTOR_PICK = "@director";
  AO.railTeamLabel = (t) => (t === "none" ? "no team" : t === AO.DIRECTOR_PICK ? "Director" : t);
  AO.railCounts = function (rows, picks, director) {
    const words = AO.findWords(picks.find);
    const teams = [...new Set(rows.flatMap((r) => r.teams).filter((t) => t !== "none" && t !== AO.DIRECTOR_PICK))].sort();
    if (rows.some((r) => r.teams.includes("none"))) teams.push("none");
    (picks.team || []).forEach((t) => { if (!teams.includes(t) && t !== AO.DIRECTOR_PICK) teams.push(t); });
    if (director || (picks.team || []).includes(AO.DIRECTOR_PICK)) teams.push(AO.DIRECTOR_PICK);
    const labels = {};
    rows.forEach((r) => { if (r.repo && !(r.repo in labels)) labels[r.repo] = r.repo_label || r.repo; });
    const repos = Object.keys(labels).sort();
    (picks.repo || []).forEach((x) => { if (!repos.includes(x)) repos.push(x); });
    const line = (group, value, among) => {
      const mine = among.filter((r) => railVals(r, group).includes(value));
      const shown = picks[group].length && !picks[group].includes(value) ? 0 : mine.filter((r) => railPasses(r, picks, words, group)).length;
      return { shown, all: mine.length };
    };
    const needs = rows.filter((r) => r.section === "needs");
    const out = { filtered: !!(picks.team.length || picks.repo.length || picks.sec.length || picks.kind.length || words.length), sections: {}, teams: {}, team_order: teams, repos: {}, repo_order: repos, repo_labels: {}, kinds: {}, heads: {} };
    const inSec = (r, s) => railVals(r, "sec")[0] === s;
    RAIL_SECS.forEach((s) => {
      out.sections[s] = line("sec", s, rows);
      out.heads[s] = { shown: rows.filter((r) => inSec(r, s) && railPasses(r, picks, words)).length, all: rows.filter((r) => inSec(r, s)).length };
    });
    teams.forEach((t) => { out.teams[t] = line("team", t, needs); });
    repos.forEach((x) => { out.repos[x] = line("repo", x, needs); out.repo_labels[x] = labels[x] || x; });
    RAIL_KINDS.forEach((k) => { out.kinds[k] = line("kind", k, rows); });
    return out;
  };
  // a text cut at the find's words (TD-280): `[[piece, matched], …]`, case-insensitive, the longer
  // word first where two overlap; pure, so the probe tests it without a page
  AO.findSplit = function (text, words) {
    const t = String(text || ""), out = [];
    if (!words.length) return [[t, false]];
    const re = new RegExp([...words].sort((a, b) => b.length - a.length).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
    let at = 0;
    for (let m; (m = re.exec(t)); ) {
      if (m.index > at) out.push([t.slice(at, m.index), false]);
      out.push([m[0], true]);
      at = m.index + m[0].length;
    }
    if (at < t.length || !out.length) out.push([t.slice(at), false]);
    return out;
  };
  // the find's words marked in the rows it shows (§4.5a *Inbox page: find*, TD-280): every match in a
  // row's text — the body, its *details* and its replies — wrapped in `<mark class="findmark">`, the
  // marks taken off first, so a find that changes or empties leaves none; text nodes only, so no
  // markup is ever built from what a row says
  AO.markFind = function (root, words) {
    if (!root) return;
    // a text already marked for these words is left alone — the poll re-filters every 20 s, and
    // re-marking would collapse a selection the person is making; a swapped row is new and unmarked
    const key = words.join(" ");
    const unmark = (el) => {
      $$("mark.findmark", el).forEach((m) => { const p = m.parentNode; m.replaceWith(document.createTextNode(m.textContent)); p.normalize(); });
      delete el.dataset.findmarked;
    };
    $$("[data-findmarked]", root).forEach((el) => { if (el.dataset.findmarked !== key) unmark(el); });
    if (!words.length) return;
    $$(".mailrow:not([hidden]) .subj, .mailrow:not([hidden]) .body, .mailrow:not([hidden]) .boardreply", root).forEach((body) => {
      if (body.dataset.findmarked === key) return;
      body.dataset.findmarked = key;
      const walk = document.createTreeWalker(body, NodeFilter.SHOW_TEXT), nodes = [];
      while (walk.nextNode()) nodes.push(walk.currentNode);
      nodes.forEach((n) => {
        const parts = AO.findSplit(n.nodeValue, words);
        if (!parts.some(([, hit]) => hit)) return;
        const frag = document.createDocumentFragment();
        parts.forEach(([piece, hit]) => {
          if (!hit) { frag.append(piece); return; }
          const mk = document.createElement("mark"); mk.className = "findmark"; mk.textContent = piece; frag.append(mk);
        });
        n.replaceWith(frag);
      });
    });
  };
  // design §4.5 screen 6 *The ledger's entries that wait on you* (TD-368, TD-565): full rows in
  // *Later*. The rules are `AO.` so that `tests/test_ui_inbox_ledger.py` runs them under node (TD-374).
  // *Later* holds something: a row coming up, a *not shown* fold, or a ledger row
  AO.laterHas = (sec) => !!sec.querySelector("#rows-coming .mailrow, details.boardfold, #ledgerforyou .mailrow, #rows-later .mailrow");
  // the poll's swap: put back whole when the server's markup changed — compared with what it sent
  // last, not with the DOM, whose `open` and `hidden` differ. True when it swapped.
  AO.ledgerSwap = function (lf, html) {
    if (!lf || typeof html !== "string" || lf.dataset.src === html) return false;
    lf.innerHTML = lf.dataset.src = html;
    return true;
  };
  // the rows are filtered as every row is; a repo's name goes with its last row shown
  AO.ledgerFilter = function (root) {
    $$(".inboxpage .ledgergroup", root).forEach((g) => { g.hidden = !$$(".ledgerrow", g).some((el) => !el.hidden); });
  };
  // a board row carries its repo and its repo's teams (TD-741); every other row its one team; a row carrying the
  // director's open mail is the Director line's too (`@director`, §4.9b *The Director filter*, TD-1935)
  const railRow = (el) => {
    const board = el.dataset.teams !== undefined;
    let teams = board ? el.dataset.teams.split(" ").filter(Boolean) : [el.dataset.team || "none"];
    if (!teams.length) teams = ["none"];
    if (el.dataset.director !== undefined) teams = [...teams, AO.DIRECTOR_PICK];
    return { section: el.dataset.section || "", teams, repo: board ? el.dataset.repo || "" : "", repo_label: board ? el.dataset.repoLabel || el.dataset.repo || "" : "", kind: el.dataset.rkind || "", find: el.dataset.find || "" };
  };

  function inboxFilter() {
    const box = $("#ifilter"); if (!box) return;
    const words = AO.findWords(rail.find);
    const num = (c, filtered) => (filtered ? `${c.shown} of ${c.all}` : `${c.all}`);
    // every row on the page, the snoozed list included (its box is not a section: a section pick
    // hides it whole, below), shown or hidden by the same rule
    $$(".inboxpage .mailrow").forEach((el) => {
      const r = railRow(el);
      el.hidden = !railPasses(r, rail, words, r.section === "snoozed" ? "sec" : "");
    });
    // …and the board's rows coming up, the fold's once it is open (TD-220) and the ledger's (TD-565):
    // counted under *Later*, by their kinds and in no number that means *due now*
    const rows = $$([...RAIL_SECS.map((k) => `#rows-${k} .mailrow`), "#rows-coming .mailrow", "details.boardfold[open] #rows-unshown .mailrow", "#ledgerforyou .mailrow"].join(", ")).map(railRow);
    // the Director line is drawn by the server where the org has a director at work or its open mail stands
    const c = AO.railCounts(rows, rail, !!$('#railteams .railline[data-value="' + AO.DIRECTOR_PICK + '"]'));
    // a team line for a picked team the poll no longer carries, so the pick can be undone
    const rt = $("#railteams");
    if (rt) c.team_order.forEach((t) => {
      if (!$$(".railline", rt).some((b) => b.dataset.value === t)) {
        rt.insertAdjacentHTML("beforeend", `<button type="button" class="railline" data-group="team" data-value="${esc(t)}" aria-pressed="false"><span class="raillabel">${esc(AO.railTeamLabel(t))}</span><span class="railn"></span></button>`);
      }
    });
    // …and a repo line for a picked repo the poll no longer carries (TD-741)
    const rr = $("#railrepos");
    if (rr) c.repo_order.forEach((x) => {
      if (!$$(".railline", rr).some((b) => b.dataset.value === x)) {
        rr.insertAdjacentHTML("beforeend", `<button type="button" class="railline" data-group="repo" data-value="${esc(x)}" aria-pressed="false" title="${esc(c.repo_labels[x] || x)}"><span class="raillabel">${esc(c.repo_labels[x] || x)}</span><span class="railn"></span></button>`);
      }
    });
    $$(".rail .railline").forEach((b) => {
      const g = b.dataset.group, v = b.dataset.value;
      const cnt = g === "sec" ? c.sections[v] : g === "kind" ? c.kinds[v] : g === "repo" ? c.repos[v] || { shown: 0, all: 0 } : c.teams[v] || { shown: 0, all: 0 };
      b.setAttribute("aria-pressed", rail[g].includes(v) ? "true" : "false");
      $(".railn", b).textContent = num(cnt, c.filtered);
      b.classList.toggle("dim", c.filtered && !cnt.shown);
    });
    $("#railclear").disabled = !c.filtered;  // held in place, so the toggles never move under the pointer (TD-423)
    // a repo's name in *Later* goes with its last ledger row shown (TD-565)
    AO.ledgerFilter(document);
    // the narrow chip row (TD-137): the number of picks on **Filters ▾**, then the team chips from
    // the same counts, picked first so a pick never scrolls out of sight
    const pn = rail.team.length + rail.repo.length + rail.sec.length + rail.kind.length + (words.length ? 1 : 0);
    const pe = $("#picksn"); if (pe) pe.textContent = pn ? `${pn}` : "";
    const ct = $("#chipteams");
    if (ct) {
      const order = [...c.team_order.filter((t) => rail.team.includes(t)), ...c.team_order.filter((t) => !rail.team.includes(t))];
      const html = order.map((t) => {
        const cnt = c.teams[t] || { shown: 0, all: 0 }, on = rail.team.includes(t);
        return `<button type="button" class="btn sm chip railline${c.filtered && !cnt.shown ? " dim" : ""}" data-group="team" data-value="${esc(t)}" aria-pressed="${on}"><span class="raillabel">${esc(AO.railTeamLabel(t))}</span> <span class="railn">${num(cnt, c.filtered)}</span></button>`;
      }).join("");
      if (ct.innerHTML !== html) {
        const had = document.activeElement && ct.contains(document.activeElement) ? document.activeElement.dataset.value : null;
        ct.innerHTML = html;
        if (had !== null) { const back = $$(".railline", ct).find((b) => b.dataset.value === had); if (back) back.focus({ preventScroll: true }); }
      }
    }
    // a section not picked is not drawn; one picked and emptied draws its heading and its empty line
    RAIL_SECS.forEach((k) => {
      const sec = $("#sec-" + k); if (!sec) return;
      sec.classList.toggle("railout", rail.sec.length > 0 && !rail.sec.includes(k));
      const h = c.heads[k];
      $("#n-" + k).textContent = c.filtered ? num(h, true) : h.all ? `${h.all}` : "";
      // *Later* says it is empty only when a pick emptied it: unfiltered, a fold and a line are not nothing; and
      // before the first build of the rows no section is empty, only still loading (§4.4 *The rows a page draws*)
      const empty = $(".note.empty", sec);
      if (empty) empty.hidden = h.shown > 0 || (k === "later" && !c.filtered) || !!$("[data-rows-loading]");
    });
    const sz = $("#snoozedbox"); if (sz) sz.classList.toggle("railout", rail.sec.length > 0);
    // the find's own count, and the folds it opens (§4.5 screen 6 *Find*): a match inside FYI or
    // the snoozed list unfolds it while the box holds words, and folds it back when the box empties
    // — unless the person had it open, whose fold memory is theirs
    const all = rows.length, shown = rows.filter((r) => railPasses(r, rail, words)).length;
    $("#findn").textContent = words.length ? `${shown} of ${all}` : "";
    AO.markFind($(".inboxpage"), words);
    ["sec-fyi", "snoozedbox"].forEach((id) => {
      const d = document.getElementById(id); if (!d) return;
      const hit = words.length && $$(".mailrow", d).some((el) => !el.hidden);
      if (hit && !d.open) { findOpened.add(id); d.open = true; }
      else if (!words.length && findOpened.has(id)) { d.open = false; if (id !== "sec-fyi") findOpened.delete(id); }  // FYI's own toggle clears it
    });
  }

  const ENTRY_ORDER = "inboxorder";
  const sess = {
    get: (k) => { try { return JSON.parse(sessionStorage.getItem(k) || "null"); } catch (e) { return null; } },
    set: (k, v) => { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* private mode: j / k then do nothing */ } },
  };
  AO.qSess = sess;
  AO.entryUrl = (id, back) => `/inbox/${encodeURIComponent(id)}${back ? `?back=${encodeURIComponent(back)}` : ""}`;
  AO.openEntry = function (id) {
    // the list the row is drawn in: the Inbox's as filtered, or the Queue's cards (TD-771), Back to it
    const queue = !!$(".queuepage"), card = !!$("#cardpage");
    // …or a card's page (TD-1762): that one card's items, Back to the page itself (`inbox_entry_page` adds `item=`)
    // on the Queue its own order, Up next's stubs' items among it (`AO.qEntryOrder`, TD-3246)
    const order = queue && !card && AO.qEntryOrder ? AO.qEntryOrder()
      : $$(card ? "#cardpage .qcard .mailrow[data-page]" : queue ? ".queuepage .qcard:not(.qoff) .mailrow[data-page]" : ".inboxpage .mailrow[data-page]")
        .filter((r) => !r.hidden).map((r) => r.dataset.msg);
    const back = card ? location.pathname : queue ? `/queue${location.search}` : location.search;
    sess.set(ENTRY_ORDER, { back, ids: order });
    location.href = AO.entryUrl(id, back);
  };
  // `j` / `k` on the page: the next and previous entry of the list as it was filtered
  AO.entryStep = function (step) {
    const page = $(".msgpage"), o = sess.get(ENTRY_ORDER);
    if (!page || "readonly" in page.dataset || !o || !Array.isArray(o.ids)) return;  // in no list
    const i = o.ids.indexOf(page.dataset.msg), next = i < 0 ? null : o.ids[i + step];
    if (next) location.href = AO.entryUrl(next, o.back || "");
  };
  AO.inboxEntry = function () {
    const page = $(".msgpage"); if (!page) return;
    const o = sess.get(ENTRY_ORDER), i = o && Array.isArray(o.ids) ? o.ids.indexOf(page.dataset.msg) : -1;
    if (i >= 0 && !("readonly" in page.dataset)) $("#msgpos").textContent = `${i + 1} of ${o.ids.length} · j / k`;
    // the row's team badge: back to the list with that team picked
    document.addEventListener("click", (e) => {
      const b = e.target.closest(".msgentry .badge.team"); if (!b) return;
      e.preventDefault();
      location.href = `/inbox?team=${encodeURIComponent(b.dataset.team || "none")}`;
    });
    // an answer here is the answer (the row's own controls and RPCs); when it takes the entry out
    // of the section it was in, the page returns to the list, and otherwise shows what it is now.
    // Only after a press of the entry's own: the top bar's 20 s poll calls this hook too, and a page
    // being read is never reloaded under the reader — nor while the composer is open over it.
    const sec = $(".msgentry .mailrow") && $(".msgentry .mailrow").dataset.section;
    let answered = false;
    document.addEventListener("click", (e) => { if (e.target.closest(".msgentry [data-act]")) answered = true; }, true);
    // the reload carries this page's press serial (TD-3262): it waits for a build begun after the press, so a press
    // that leaves the entry standing, changed — Pause, Resume, Send to reviewer — is drawn as it left it
    const reload = () => {
      const u = new URL(location.href), n = AO.pressNow();
      if (n) u.searchParams.set("press", String(n)); else u.searchParams.delete("press");
      location.replace(u.toString());
    };
    AO.refreshInboxPage = async () => {
      const got = await AO.refreshInboxCount(true);
      if (!answered || document.querySelector("dialog[open]")) return;
      answered = false;
      const still = got && got.sections && (got.sections[sec] || []).includes(page.dataset.msg);
      if (got && !got.agent_down && !still) location.href = page.dataset.back; else reload();
    };
    // drawn before the press's build (`data-rows-after="0"`): reloaded once more, with the same serial, on each
    // `rows` event whose `inbox` moved, until a draw is past the press or the serial's age ends — never while its
    // reply box holds text, which a reload would drop; with no press of its own under way it re-reads on no event
    if (page.dataset.rowsAfter === "0" && AO.pressNow()) {
      // from the `inbox` revision the page was drawn at: a build that ended before the stream joined is seen on the
      // join's own event (review of #6262)
      const drawn = page.dataset.inboxRev === undefined ? NaN : Number(page.dataset.inboxRev);
      const onRows = AO.rowsMoved("inbox", drawn);
      connectEvents((ev) => {
        if (!onRows(ev) || !AO.pressNow()) return;
        if (AO.entryTyping()) return;
        reload();
      }, "light=1");
    }
  };
  // whether the message page's reply box holds text (a reload would drop it)
  AO.entryTyping = () => $$(".msgpage textarea, .msgpage input[type=text]").some((t) => (t.value || "").trim());

  // design §4.5a *team card: Members…* and the *Members dialog* (§4.9, TD-163, built by TD-172). The
  // listing is the definition as `org.yml` writes it, with the sessions holding each entry; Add and
  // Remove edit the file through the UI process and, on a live team, start or wind down the members;
  // **− / +** set a line's size, a setting, on every team a repo's included (§4.9 *A team's size*,
  // TD-1165). Every name here is text (`esc`); a refusal is said in the dialog, which stays open.
  AO.membersConfirm = function (e, team) {
    const ss = e.sessions || [];
    const up = ss.filter((x) => x.id && !["exited", "closed", "not live"].includes(x.state)).map((x) => x.name);
    const edit = `removes the ${e.name || e.role} line`;
    const shared = new Set(e.shared || []), down = up.filter((n) => !shared.has(n));
    const runs = e.twice ? `; another entry still names ${ss.filter((x) => shared.has(x.name)).map((x) => x.name).join(", ")}, so it runs on` : "";  // TD-268
    return `Remove from ${team}? It edits org.yml (${edit})` + (down.length ? ` and winds down ${down.join(", ")} — Wrap up's prompt, never a kill; each card stays until Forget` : "") + runs + ".";
  };
  // **−**'s confirm names the session it winds down (§4.5a *Members dialog* **− / +**); "" where it
  // winds none down — a stopped team, or a line whose last name no kept member holds — and asks nothing
  AO.membersSizeConfirm = function (e, team) {
    if (!e.down) return "";
    return `${team}: ${e.name || e.role} ${e.size} → ${e.size - 1}? It winds down ${e.down} — Wrap up's prompt, never a kill; its card stays until Forget.`;
  };
  // **up to** (§4.5a *Members dialog* **up to**, §4.9 *Scaling with the work*, td-max, TD-1545): a number field on
  // each member line and each seat, the line's ceiling — the default's (size + 2) where none is written, blank on a
  // team at `off`, `0` on one stored at `0` — drawn disabled with its reason where it may not scale
  AO.membersUpTo = function (name, u) {
    if (!u) return "";
    const v = u.value === null || u.value === undefined ? "" : String(u.value);
    const dis = u.why ? ` disabled title="${esc(u.why)}"` : ` title="${u.default ? "the default ceiling, its size + 2" : "the most sessions this line runs at once"} — a setting, the definition untouched; at or below its size, no scaling"`;
    return ` <label class="mupto meta">up to <input class="input sm" type="number" min="0" step="1" data-mupto="${esc(name)}" value="${esc(v)}"${dis} aria-label="up to, ${esc(name)}"></label>`
      + (u.why ? ` <span class="meta">${esc(u.why)}</span>` : "")
      // the line read as its range and extras, its newest fill or stop beside it (§4.9 *What the person sees*, TD-1548)
      + (u.range ? ` <span class="meta mrange">${esc(u.range)}${u.last ? ` · ${esc(u.last)}` : ""}</span>` : "");
  };
  // a lowered **up to**'s confirm names each live extra it winds down (the highest-placed past the new ceiling);
  // "" where it winds none down — a stopped team, a raise, or no live extra past it — and asks nothing
  AO.membersMaxConfirm = function (name, u, n, team, live) {
    if (!live || !u) return "";
    const keep = Math.max(n - (u.size || 0), 0);
    const down = (u.extras || []).slice(keep).filter((x) => x.id && !["exited", "closed", "not live"].includes(x.state)).map((x) => x.name);
    if (!down.length) return "";
    return `${team}: ${name} up to ${n}? It winds down ${down.join(", ")} — Wrap up's prompt, never a kill; its record is dropped once it closes.`;
  };
  // a member line's row: role · name · lane, then − size + (*2 (file says 1)*), *· from the next Start* on a
  // stopped team whose size is above its count, the sessions holding it, and Remove (disabled on a repo's team)
  AO.membersRow = function (e, v) {
    const who = (h) => h ? `${esc(h.name)} · ${esc(h.state)}` : "";
    const held = (e.sessions || []).map(who).join(", ");
    const off = v.editable ? "" : ` disabled title="${esc(v.note || "")}"`;
    const rm = ` <span class="grow"></span><button class="btn sm ghost" type="button" data-mremove="${e.index}"${off}>Remove</button>`;
    const twin = e.twice ? ` disabled title="another entry shares a name with this line: rename one of them in the definition"` : "";
    const size = `<button class="btn sm ghost" type="button" data-msize="${e.index}" data-step="-1"${twin || (e.size > 0 ? "" : " disabled")} title="one session fewer on this line — a setting, the definition untouched" aria-label="one fewer ${esc(e.name || e.role)}">−</button>`
      + ` <span class="msize">${esc(e.words || String(e.size))}</span> `
      + `<button class="btn sm ghost" type="button" data-msize="${e.index}" data-step="1"${twin} title="one session more on this line — a setting, the definition untouched" aria-label="one more ${esc(e.name || e.role)}">+</button>`
      + (e.next_start ? ` <span class="meta">· from the next Start</span>` : "")
      + AO.membersUpTo(e.name || e.role, e.up_to);
    const sep = held && (e.up_to || {}).range ? "· " : "";  // the line's range before its sessions (TD-1548)
    return `<div class="row gap wrap"><span>${esc(e.role)} · ${esc(e.name || e.role)} · ${esc((e.lane || []).join(", ") || "—")} ·</span>${size}<span class="meta">${sep}${held}</span>${rm}</div>`;
  };
  async function openMembers(team) {
    const dlg = $("#membersdlg"); if (!dlg) return;
    const err = $("#memberserr");
    const say = (m) => { err.textContent = m || ""; err.classList.toggle("hidden", !m); };
    let v;
    async function load() {
      const r = await fetch(`/api/teams/${encodeURIComponent(team)}/members`);
      v = await r.json();
      if (!r.ok) { say(v.detail || "the definition could not be read"); return; }
      $("#membershead").textContent = `Members of ${team}`;
      $("#membersnote").textContent = v.live ? "live: + starts the line's next member under the manager and − winds one down; Add member and Remove edit the definition" : "stopped: an edit is the definition or the size only — the next Start brings it";
      const who = (h) => h ? `${esc(h.name)} · ${esc(h.state)}` : "";
      const rows = [];
      if (v.manager) rows.push(`<div class="row gap wrap"><span class="meta">manager</span> ${who(v.manager)}${AO.membersUpTo(v.manager.name, v.manager.up_to)}</div>`);
      if (v.techlead) rows.push(`<div class="row gap wrap"><span class="meta">techlead seat</span> ${who(v.techlead)}${AO.membersUpTo(v.techlead.name, v.techlead.up_to)}</div>`);
      v.members.forEach((e) => rows.push(AO.membersRow(e, v)));
      // each seat under `seats:` a row of its own carrying **up to** alone: no − / +, no Remove
      (v.seats || []).forEach((x) => rows.push(`<div class="row gap wrap"><span class="meta">seat · ${esc(x.trigger || "")}</span> ${who(x)}${AO.membersUpTo(x.name, x.up_to)}</div>`));
      // a definition that already names one session twice says so (TD-268): Remove on either line keeps the session
      if ((v.twice || []).length) rows.push(`<div class="row gap"><span class="meta">named twice: ${v.twice.map(esc).join(", ")} — Remove one line; the session runs on</span></div>`);
      $("#memberslist").innerHTML = rows.join("");
      // a repo's team: Add member drawn disabled, the reason and **Open file** beside it (§4.5a, TD-1165)
      ["#maddrole", "#maddname", "#maddlane", "#maddgo"].forEach((q) => { $(q).disabled = !v.editable; });
      const why = $("#maddwhy"); why.textContent = v.editable ? "" : v.note || ""; why.classList.toggle("hidden", !!v.editable);
      const of = v.open_file;
      $("#maddopen").innerHTML = of ? `<a class="editor btn sm ghost" data-file-link href="${esc(of.url)}" data-label="${esc(of.label)}"${of.folder ? ` data-folder="${esc(of.folder)}" data-wait="${esc(String(of.wait))}"` : ""} title="open ${esc(v.source || "")} in ${esc(of.label)}">Open file</a>` : "";
      const sel = $("#maddrole");
      sel.innerHTML = (v.roles || []).filter((x) => x !== "plain").map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
      if ([...sel.options].some((o) => o.value === "grinder")) sel.value = "grinder";
      // the next free name of the team's pattern, never an existing member's (TD-268)
      const fill = () => { $("#maddname").value = (v.next || {})[sel.value] || sel.value; };
      sel.onchange = fill; fill();
    }
    say(""); await load();
    // **up to**: a number written on change (Enter or leaving the field), never per keystroke
    // Enter in the field writes it, never the dialog's form submitting (which would close the dialog): the blur
    // fires its change
    $("#memberslist").onkeydown = (ev) => {
      if (ev.key === "Enter" && ev.target.closest && ev.target.closest("[data-mupto]")) { ev.preventDefault(); ev.target.blur(); }
    };
    $("#memberslist").onchange = async (ev) => {
      const f = ev.target.closest && ev.target.closest("[data-mupto]"); if (!f || f.disabled) return;
      const line = f.dataset.mupto, n = Number(f.value);
      if (f.value === "" || !Number.isInteger(n) || n < 0) { say("an up to is a whole number of sessions, 0 or more"); return load(); }
      const all = [v.manager, v.techlead, ...(v.seats || [])].filter(Boolean).map((h) => [h.name, h.up_to]).concat(v.members.map((e) => [e.name || e.role, e.up_to]));
      const u = (all.find(([k]) => k === line) || [])[1];
      const ask = AO.membersMaxConfirm(line, u, n, team, v.live);
      if (ask && !confirm(ask)) return load();
      await AO.timePress("members_max", async (clock) => {
        const r = await clock.fetch(`/api/teams/${encodeURIComponent(team)}/members`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "max", line, n }) });
        const got = await r.json();
        if (!r.ok) say(got.detail || "refused"); else { say(""); AO.toast(got.text, true); }
      });
      return load();
    };
    $("#memberslist").onclick = async (ev) => {
      const z = ev.target.closest("[data-msize]");
      if (z) {
        const e = v.members.find((m) => String(m.index) === z.dataset.msize); if (!e) return;
        const step = Number(z.dataset.step), ask = step < 0 ? AO.membersSizeConfirm(e, team) : "";
        if (ask && !confirm(ask)) return;
        const ok = await AO.timePress("members_size", async (clock) => {
          const r = await clock.fetch(`/api/teams/${encodeURIComponent(team)}/members`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "size", line: e.name || e.role, step }) });
          const got = await r.json();
          if (!r.ok) return say(got.detail || "refused");
          say(""); AO.toast(got.text, true); return true;
        });
        return ok ? load() : undefined;
      }
      const b = ev.target.closest("[data-mremove]"); if (!b || b.disabled) return;
      const e = v.members.find((m) => String(m.index) === b.dataset.mremove); if (!e) return;
      if (!confirm(AO.membersConfirm(e, team))) return;
      const ok = await AO.timePress("members_remove", async (clock) => {
        const r = await clock.fetch(`/api/teams/${encodeURIComponent(team)}/members`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "remove", index: e.index, role: e.role }) });
        const got = await r.json();
        if (!r.ok) return say(got.detail || "refused");
        say(""); AO.toast(got.text, true); return true;
      });
      if (ok) await load();
    };
    $("#maddgo").onclick = async () => {
      const body = { action: "add", role: $("#maddrole").value, name: $("#maddname").value, lane: $("#maddlane").value };
      const ok = await AO.timePress("members_add", async (clock) => {
        const r = await clock.fetch(`/api/teams/${encodeURIComponent(team)}/members`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        const got = await r.json();
        if (!r.ok) return say(got.detail || "refused");
        say(""); AO.toast(got.text, true); return true;
      });
      if (ok) await load();
    };
    if (!dlg.open) dlg.showModal();
  }
  document.addEventListener?.("click", (e) => {
    const b = e.target.closest && e.target.closest("[data-members]"); if (!b) return;
    e.preventDefault(); openMembers(b.dataset.members);
  });

  // design §4.5a **Add entry…** and the *Add entry form* (§4.9 *Add an entry to the ledger*, TD-219
  // slice 3): one form from the Repo page and the team card's Repo facet, the repo fixed by the press.
  // **Hand to the techlead** (slice 4) sends the words to `entry_add` and toasts the message's id, a
  // link to its page. **Open a session** starts an interactive session in a new worktree and goes to its Focus with the
  // composer holding the values block and the words (`entry.md`'s lines are its start context, TD-1664) — kept here as that session's draft until sent
  // (`AO.draftKey`); nothing is typed into the pane. The page writes no file.
  AO.draftKey = (sid) => `ao.draft.${sid}`;
  let entryAttach = null;
  function openEntry(repo) {
    const dlg = $("#entrydlg"); if (!dlg) return;
    if (!entryAttach && $("#entryattach")) {
      const button = $("#entryattach");
      entryAttach = AO.wireEntryAttach(
        { dlg, button, input: $("#entryattachfile"), cancel: $("#entryattachcancel"), text: $("#entrywhat"), note: $("#entryattachnote") },
        (held) => AO.draftUpload(held, Number(button.dataset.piece)),
      );
    }
    if (entryAttach) entryAttach.open();
    const draft = () => (entryAttach ? entryAttach.draft() : "");
    const err = $("#entryerr");
    const say = (m) => { err.textContent = m || ""; err.hidden = !m; };
    const type = () => (dlg.querySelector("input[name=entrytype]:checked") || {}).value || "debt";
    const priority = () => (dlg.querySelector("input[name=entrypriority]:checked") || {}).value || "medium";
    let asked = 0;  // a later Type press or keystroke wins over an earlier answer that arrives after it
    // §4.5a *Add entry form: Name* (TD-677): untouched, the box follows the plan's default; typed in, it is
    // the person's, sent with every read; emptied, the default is its placeholder and the press takes it
    const nameBox = $("#entryname");
    let named = false;
    const typed = () => (named && nameBox.value.trim() ? nameBox.value : "");
    // the **Team** pick (TD-740): drawn where two or more teams service the repo; blank is the first with a seat
    const teamSel = $("#entryteam"), picked = () => (teamSel ? teamSel.value : "");
    if (teamSel) { teamSel.innerHTML = ""; teamSel.dataset.teams = ""; teamSel.onchange = plan; }
    let handWhy = "…";  // **Hand to the techlead**'s reason to be disabled, from the plan (TD-219 slice 4)
    let busy = false;  // a hand in flight: nothing re-enables the button under it, so one press hands once
    const hand = $("#entryhand");
    // disabled with its reason where no team or seat takes it, and while **What** is empty (§4.5a)
    const handState = () => {
      const empty = !$("#entrywhat").value.trim();
      hand.disabled = busy || !!handWhy || empty;
      hand.title = handWhy || (empty ? "write what the entry is first" : "");
      AO.offWhy($("#entryhandoff"), handWhy ? "" : hand.title);  // a seat's own reason is the line under it
    };
    $("#entrywhat").oninput = handState;
    // no read of the plan blanks a line (TD-1190): each is written from the answer, and only where its text changed
    const put = (sel, text) => { const el = $(sel); if (el && el.textContent !== text) el.textContent = text; };
    async function plan() {
      const mine = ++asked;
      let r, v;
      try {
        const q = (typed() ? `&name=${encodeURIComponent(typed())}` : "") + (picked() ? `&team=${encodeURIComponent(picked())}` : "");
        r = await fetch(`/api/entry/plan?repo=${encodeURIComponent(repo)}&type=${encodeURIComponent(type())}${q}`);
        v = await r.json();
      } catch (e) { if (mine === asked) { say(`the page could not ask: ${e.message}`); $("#entrygo").disabled = true; } return; }
      if (mine !== asked) return;
      if (!r.ok) { say(v.detail || "the repo could not be read"); $("#entrygo").disabled = true; return; }
      say(""); $("#entrygo").disabled = !!v.name_why;
      nameBox.placeholder = v.default || "";
      if (!named) nameBox.value = v.default || "";
      put("#entrywhere", `${v.repo} · ${v.ledger}`);
      const ts = (v.teams || []).map((t) => t.team), set = [...ts].sort().join(" ");
      if (teamSel && set !== (teamSel.dataset.teams || "")) {
        // the options once per set of teams, in the plan's order — the blank first, *first with a seat* — read
        // with no pick, so the blank names the first; a pick stays picked
        const was = picked(), first = v.picked ? {} : (v.teams || []).find((t) => t.seat) || {};
        teamSel.innerHTML = [`<option value="">${esc(first.team ? `first with a seat (${first.team})` : "first with a seat")}</option>`, ...ts.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`)].join("");
        teamSel.dataset.teams = set;
        teamSel.value = ts.includes(was) ? was : "";
      }
      if ($("#entryteamrow")) $("#entryteamrow").hidden = ts.length < 2;
      // a name that is not free: its reason stands in place of the line, and the button is disabled
      put("#entryline", v.name_why || v.line || "");  // the server's whole sentence, the page wrapping nothing
      $("#entryline").classList.toggle("bad", !!v.name_why); nameBox.classList.toggle("bad", !!v.name_why);  // as the *taken* shot draws it
      const h = v.hand || { why: "the host agent did not say who takes it" };
      handWhy = h.why || "";
      put("#entryseat", h.name || h.to || "");
      $("#entryhandwhat").hidden = !!handWhy;
      put("#entrywhen", h.why || h.line || "");  // the reason in place of both lines, else when it is read
      if (entryAttach) entryAttach.refuse(v.attach || "");
      handState();
    }
    hand.onclick = () => AO.timePress("entry_hand", async (clock) => {
      if (busy) return;
      busy = true; handState();
      let r, got;
      try {
        r = await clock.fetch("/api/entry/hand", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repo, type: type(), priority: priority(), words: $("#entrywhat").value, draft: draft(), team: picked() }) });
        got = await r.json();
      } catch (e) { busy = false; handState(); return say(`the page could not ask: ${e.message}`); }
      if (!r.ok) { busy = false; handState(); return say(got.detail || "refused"); }
      busy = false;
      dlg.close();
      AO.toast(got.text, true, got.href);
    });
    $("#entrywhere").textContent = repo;
    $("#entrywhat").value = ""; $("#entryseat").textContent = ""; $("#entrywhen").textContent = ""; $("#entryline").textContent = "";
    named = false; nameBox.value = ""; nameBox.placeholder = ""; nameBox.classList.remove("bad"); $("#entryline").classList.remove("bad");
    // checked as typed, debounced as New session's name field is (§4.5a *New session: name field → holder*)
    nameBox.oninput = () => { named = true; clearTimeout(nameBox._t); nameBox._t = setTimeout(plan, 250); };
    dlg.querySelector("input[name=entrytype][value=debt]").checked = true;
    dlg.querySelector("input[name=entrypriority][value=medium]").checked = true;  // each opening starts at Medium
    dlg.querySelectorAll("input[name=entrytype]").forEach((x) => { x.onchange = plan; });
    $("#entrygo").onclick = () => AO.timePress("entry_session", async (clock) => {
      $("#entrygo").disabled = true;
      let r, got;
      const op = AO.mintKey();
      AO.opMineAdd(op);
      try {
        r = await clock.fetch("/api/entry/session", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ repo, type: type(), priority: priority(), words: $("#entrywhat").value, draft: draft(), name: typed(), op, wait: AO.OP_WAIT }) });
        got = await r.json();
      } catch (e) { $("#entrygo").disabled = false; return say(`the page could not ask: ${e.message}`); }
      if (!r.ok) { $("#entrygo").disabled = false; return say(got.detail || "refused"); }
      if (got.state === "running") {  // the session starts behind the press (§4.4, TD-3195): *starting…* till it ends
        say("starting…");
        try { got = { ...got, id: ((await AO.opAnswer(got, { clock })) || {}).id }; }
        catch (e) { $("#entrygo").disabled = false; return say(e.message); }
        if (!got.id) { $("#entrygo").disabled = false; return say(AO.START_LOST); }
      }
      try { localStorage.setItem(AO.draftKey(got.id), got.text); } catch (_) { /* no storage: Focus opens with an empty composer */ }
      // …and Focus opens it, filled and focused, once: a draft the person folded stays on the bar (TD-500)
      try { sessionStorage.setItem("ao.draft.open", got.id); } catch (_) { /* no storage: it waits on the bar */ }
      clock.moving = true;
      location.href = `/focus/${encodeURIComponent(got.id)}`;
    });
    say(""); plan();
    if (!dlg.open) dlg.showModal();
    $("#entrywhat").focus();
  }
  document.addEventListener?.("click", (e) => {
    const b = e.target.closest && e.target.closest("[data-addentry]"); if (!b) return;
    e.preventDefault(); openEntry(b.dataset.addentry);
  });

  AO.org = function () {
    // the Repo page's team link lands here filtered to that team (§4.5a *Repo page: links*)
    const wantTeam = new URLSearchParams(location.search).get("team");
    if (wantTeam) $("#filter").value = "team:" + wantTeam;
    $("#filter").addEventListener("input", layout);
    $("#retry").addEventListener("click", () => location.reload());
    const box = $("#groups");
    // The card's team badge filters the page to that team; pressing it again takes the word out.
    box.addEventListener("click", (e) => {
      const b = e.target.closest(".badge.team"); if (!b) return;
      e.preventDefault();
      const f = $("#filter");
      f.value = AO.orgToggleWord(f.value, "team:" + b.dataset.team);
      layout();
    });
    // Start, Wind down and Stop now are all on the team's card, and so is its fold.
    wireGroups(box);
    const rollupBox = $("#rollup");
    if (rollupBox) AO.rollupWire(rollupBox);
    layout();
    // a load with a row's hash lands there once the groups are drawn; a hash naming nothing drawn is dropped
    const landKey = AO.rollupKey(location.hash);
    if (landKey && !rollupLand(landKey)) history.replaceState(null, "", location.pathname + location.search);
    if (popChan()) popChan().postMessage({ who: true });  // the popped windows answer with their ids
    connectEvents((ev) => groupsEvent(ev, ""));
  };


  // ---- the Repo page (design §4.5 screen 11, TD-176 slice 5, TD-740) ----
  // The page's top is the repo's items of the Org — its line, its teams' whole cards, its no-team
  // strip — kept by the Org's own deltas (`groupsEvent` with the repo); its lists are `repo_part.html`,
  // re-read on a poll and on every `repos` or `doing` event. The facets' selectors and the folds are
  // the team card's, the doing chips are remembered per browser, and a typed Deny reason survives a re-read.
  // design §4.5 screen 9 **Transcript** (TD-166): the page is a snapshot drawn by the server; the one
  // script is *earlier turns*, which fetches the twenty before the first shown and puts them in the
  // button's place — above the turns already there. Folds are plain <details>, remembered nowhere.
  AO.transcript = function () {
    const box = $("#transcript"); if (!box) return;
    const id = box.dataset.id;
    showLocalTimes();
    // a path in a turn (TD-691): served only where the page draws its editor button
    let pe = null;
    try { pe = box.dataset.paths ? JSON.parse(box.dataset.paths) : null; } catch (e) { pe = null; }
    if (pe && pe.file) {
      const asker = AO.pathsAsker((runs) => fetch(`/api/sessions/${encodeURIComponent(id)}/paths`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ runs }),
      }).then((r) => (r.ok ? r.json() : Promise.reject(r.status))));
      box.addEventListener("mouseover", (ev) => AO.transcriptBlock(ev.target.closest(".tturns > *"), asker, pe));
    }
    // the twenty turns before the first shown, in the button's place; true when they came
    const earlier = async (b) => {
      b.disabled = true;
      try {
        // an ended run's page carries its `run` beside `before`, so the fragment reads the same file (§4.5 screen 9, TD-2680)
        const run = box.dataset.run ? `&run=${encodeURIComponent(box.dataset.run)}` : "";
        const res = await fetch(`/transcript/${encodeURIComponent(id)}?part=1&before=${encodeURIComponent(b.dataset.before)}${run}`);
        const html = await res.text();
        if (!res.ok) { b.insertAdjacentHTML("afterend", html); return false; }
        const wrap = b.closest(".tearlier");
        const tmp = document.createElement("div"); tmp.innerHTML = html;
        const got = tmp.querySelector(".tturns");
        const shown = $("#tshown");
        if (shown && got) shown.textContent = String((+shown.textContent || 0) + (+got.dataset.turns || 0));
        wrap.replaceWith(...tmp.childNodes);
        showLocalTimes();
        return true;
      } finally { b.disabled = false; }
    };
    box.addEventListener("click", (ev) => {
      const b = ev.target.closest('[data-act="transcript-earlier"]'); if (!b || b.disabled) return;
      earlier(b);
    });
    // **Opened with `?at=<time>`** (§4.5 screen 9, TD-977): the Prompts card's way in for a prompt that
    // left the terminal's history — earlier turns fetched as the button does until the prompt sent at
    // that time is held, the file's start, or `TRANSCRIPT_SEEK` fetches
    const at = new URLSearchParams(location.search).get("at");
    if (!at) return;
    const say = (text) => { const n = document.createElement("p"); n.className = "note tseek"; n.textContent = text; box.prepend(n); };
    AO.transcriptSeek(
      () => [...box.querySelectorAll(".tprompt [data-at]")].find((el) => el.dataset.at === at) || null,
      () => { const b = box.querySelector('[data-act="transcript-earlier"]'); return b ? earlier(b) : Promise.resolve(null); },
    ).then((r) => {
      if (r.found) { const p = r.found.closest(".tprompt"); p.classList.add("tfound"); p.scrollIntoView({ block: "center" }); }
      else if (r.why === "start") say("that prompt is not in this transcript");
      else if (r.why === "further") say("that prompt is further back — press earlier turns");
      else say("earlier turns could not be read — press earlier turns");
    }, () => say("earlier turns could not be read — press earlier turns"));
  };
  AO.TRANSCRIPT_SEEK = 50;  // fetches a `?at=` makes before it hands over to **earlier turns**
  // The seek behind `?at=` (§4.5 screen 9): `find()` the prompt held, else `more()` — the next twenty
  // turns, resolving true when they came, false when a fetch failed, null at the file's start. Resolves
  // `{found}`, or `{why}`: "start", "further" (at `TRANSCRIPT_SEEK` fetches) or "failed". Pure, for a test.
  AO.transcriptSeek = async function (find, more) {
    for (let n = 0; ; n++) {
      const found = find();
      if (found) return { found };
      if (n >= AO.TRANSCRIPT_SEEK) return { why: "further" };
      const got = await more();
      if (got === null) return { why: "start" };
      if (!got) return { why: "failed" };
    }
  };

  // The id a page's hash names, or "" — a hash that does not decode names nothing. Pure, for a test.
  AO.hashId = function (hash) {
    try { return decodeURIComponent(String(hash || "").replace(/^#/, "")); } catch (e) { return ""; }
  };

  // A card's move on a Repo page (design §4.4 *A move lands*, TD-901): `own` the repo's own Up next cards,
  // in the whole order `order`. The neighbours are adjacent among `own`, but ⤒ names as `prev` the
  // whole-order card just before the repo's first and a move past the repo's last names as `next` the
  // whole-order card just after it, so a press never leaves the span between the repo's own cards. The
  // card lands as the flush puts it: just after `prev`, else just before `next`, past other repos' cards.
  // `{prev, next, order}` or null for a move that leaves the card where it is. Pure, for a test.
  AO.rankMoveScoped = function (order, own, id, how) {
    const i = own.indexOf(id); if (i < 0 || order.indexOf(id) < 0) return null;
    const rest = own.filter((x) => x !== id), whole = order.filter((x) => x !== id);
    let at;
    if (how === "top") at = 0;
    else if (how === "up") at = i - 1;
    else if (how === "down") at = i + 1;
    else {
      const j = rest.indexOf(how && (how.before || how.after)); if (j < 0) return null;
      at = how.before ? j : j + 1;
    }
    if (at < 0 || at > rest.length || at === i || !rest.length) return null;
    const prev = at > 0 ? rest[at - 1] : (whole[whole.indexOf(rest[0]) - 1] ?? null);
    const next = at < rest.length ? rest[at] : (whole[whole.indexOf(rest[rest.length - 1]) + 1] ?? null);
    const k = prev !== null ? whole.indexOf(prev) + 1 : next !== null ? whole.indexOf(next) : 0;
    return { prev, next, order: [...whole.slice(0, k), id, ...whole.slice(k)] };
  };

  // ---- The repos take turns (design §4.5 screen 12 *The repos take turns*; TD-3419, built by TD-3669) ----
  // `rank` is Up next's cards in **key order** (`data-uprank`), `cards` a Map of id → `{repos, shown, el}` (a drawn card,
  // or a stub with no `el`). A card's numbers are counted from that order by the repos it carries, never from the
  // order down the page: id → `[[repo, n]]`, in the card's repos' order, as the server's `places`. Pure, for a test.
  AO.qNumbers = function (rank, cards) {
    const per = new Map(), out = new Map();
    rank.forEach((id) => out.set(id, ((cards.get(id) || {}).repos || []).map((r) => {
      per.set(r, (per.get(r) || 0) + 1);
      return [r, per.get(r)];
    })));
    return out;
  };
  // Up next as drawn: every repo's 1, then every repo's 2, a card at its smallest number, the cards of one number in
  // key order. `cards` in key order, `{id, repos}` each; `rank.turns` in `sessionorc` reads the same table of cases
  AO.qTurns = function (cards) {
    const smallest = (places) => (places && places.length ? Math.min(...places.map((p) => p[1])) : 0);
    const map = new Map(cards.map((c) => [c.id, c])), rank = cards.map((c) => c.id), nums = AO.qNumbers(rank, map);
    return [...rank].sort((a, b) => smallest(nums.get(a)) - smallest(nums.get(b)));  // a stable sort
  };
  // ---- A move stays among its repo's cards (§4.5 screen 12 *A move stays among its repo's cards*) ----
  // the cards sharing a repo with `id`, itself among them, in key order; with `repo`, that repo's cards
  AO.qMates = function (rank, cards, id, repo) {
    const mine = new Set(repo ? [repo] : (cards.get(id) || {}).repos || []);
    return rank.filter((x) => x === id || ((cards.get(x) || {}).repos || []).some((r) => mine.has(r)));
  };
  // the repo a card moves in: of its repos in which the picks show another Up next card, the one where its number is
  // smallest, the first by name where two are equal; null where there is none
  AO.qMovingRepo = function (rank, cards, id, nums) {
    const shown = (r) => AO.qMates(rank, cards, id, r).some((x) => x !== id && (cards.get(x) || {}).shown);
    const got = ((nums || AO.qNumbers(rank, cards)).get(id) || []).filter(([r]) => shown(r));
    got.sort((a, b) => a[1] - b[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
    return got.length ? got[0][0] : null;
  };
  // `how` "up" or "down" names the nearest mate of the moving repo with a smaller or a larger number that the picks
  // show, "top" the first of all the cards sharing any repo, shown or not: `{before: id}` / `{after: id}`, or null
  // where the arrow has no such mate (drawn disabled). Pure, for a test.
  AO.qArrow = function (rank, cards, id, how) {
    if (how === "top") {
      const all = AO.qMates(rank, cards, id);
      return all.indexOf(id) > 0 ? { before: all[0] } : null;
    }
    const repo = AO.qMovingRepo(rank, cards, id);
    if (repo === null) return null;
    const mates = AO.qMates(rank, cards, id, repo), i = mates.indexOf(id), shown = (x) => (cards.get(x) || {}).shown;
    if (i < 0) return null;
    if (how === "up") { const m = mates.slice(0, i).reverse().find(shown); return m ? { before: m } : null; }
    const m = mates.slice(i + 1).find(shown);
    return m ? { after: m } : null;
  };
  // A drag's place: `others` the moving repo's mates drawn in turn, down the page, the dragged card left out; `mids`
  // each one's middle height, `ns` each one's number in the repo; `k` the dragged card's own number there; `at` how
  // many of them are drawn above the dragged card. The card goes between the two the pointer at `y` is between: just
  // after the upper one where its number is smaller than that one's, just before the lower one where it is larger.
  // `{way, n}`, `n` the number it would take, or null: where it was picked up, and where its number is already between
  // theirs. Pure.
  AO.qSpot = function (others, mids, ns, k, at, y) {
    const i = mids.filter((m) => m < y).length;
    if (i === at) return null;
    if (i > 0 && k < ns[i - 1]) return { way: { after: others[i - 1] }, n: ns[i - 1] };
    if (i < others.length && k > ns[i]) return { way: { before: others[i] }, n: ns[i] };
    return null;
  };
  // `list` with `id` just before or after the card `way` names; `list` as it is where that card is not on it
  AO.qPlaced = function (list, id, way) {
    const anchor = way.before || way.after, rest = list.filter((x) => x !== id), j = rest.indexOf(anchor);
    if (j < 0) return list;
    rest.splice(way.before ? j : j + 1, 0, id);
    return rest;
  };
  // What a Queue move sends (§4.4 *A move names one card and a repo*): the one card passed, `prev` or `next`, and
  // `scope`, a repo the two share — the card's moving repo `repo` where it is one of them, else the first by name.
  // `latest` is the latest reading's key order (null: none read): where the passed card has left it, the nearest of
  // the scope's drawn cards still there stands for it, the one above it for a `prev` and below it for a `next`; with
  // none, `refused`. `{prev | next, scope, order, latest}`, `order` the drawn copy's key order with the card moved.
  AO.qMove = function (rank, latest, cards, id, way, repo) {
    let anchor = way.before || way.after;
    const mine = (cards.get(id) || {}).repos || [];
    const shared = ((cards.get(anchor) || {}).repos || []).filter((r) => mine.includes(r)).sort();
    if (!shared.length) return null;
    const scope = shared.includes(repo) ? repo : shared[0];
    if (latest && !latest.includes(anchor)) {
      const mates = AO.qMates(rank, cards, anchor, scope), at = mates.indexOf(anchor);
      const near = way.before ? mates.slice(at + 1) : mates.slice(0, at).reverse();
      anchor = near.find((x) => x !== id && (cards.get(x) || {}).el && latest.includes(x));
      if (anchor === undefined) return { order: rank, refused: "the order changed — Refresh first" };
    }
    const sent = way.before ? { before: anchor } : { after: anchor };
    return {
      ...(way.before ? { next: anchor } : { prev: anchor }), scope,
      order: AO.qPlaced(rank, id, sent), latest: latest ? AO.qPlaced(latest, id, sent) : null,
    };
  };
  // the number, or numbers, a drawn ticket card's block says (`ui/ticket.py`'s words), written from `places`
  AO.qRenumber = function (card, places) {
    const block = card.querySelector(":scope > .qblock");
    if (!block || !places.length) return;
    const lines = [...block.querySelectorAll("small")], nums = [...new Set(places.map(([, n]) => String(n)))];
    const say = (el, text) => { if (el && el.textContent !== text) el.textContent = text; };
    if (block.classList.contains("b-next")) {
      say(block.querySelector(".qbword"), nums.join(" · "));
      places.forEach(([r, n], i) => say(lines[i], nums.length === 1 ? `next in ${r}` : `${n} in ${r}`));
    } else if (block.classList.contains("b-you")) {
      places.forEach(([r, n], i) => say(lines[i], `No. ${n} in ${r}`));
    }
  };

  // ---- The page holds still (design §4.5 screen 12 *The page holds still*; TD-1558, built by TD-1761) ----
  // The page keeps two copies: the drawn one the person sees, and the latest reading each re-read replaces. A re-read
  // patches values in place and counts every place change in the bar; **Refresh** draws the reading whole. These
  // helpers are kept out of the Queue's closure so a card's own page (TD-1762) reads with them too.
  // an item's or a row's block on its card: a Decide or Do section, the Read fold, the ✓ n done fold, the rows
  AO.qBlockOf = (el) => {
    const s = el.closest(".qsec[data-sec]");
    if (s) return s.dataset.sec;
    if (el.closest("details.qfold")) return "done";
    if (el.closest("details.qread")) return "read";
    return el.closest(".qrows") ? "rows" : "head";
  };
  // the entries a ticket card holds, drawn or not (`data-entries`, §4.5 screen 12 *The Queue draws no rows*): the top
  // first, `{q, s, t, st, d}`; null on a card that draws its rows
  AO.qEntries = (card) => {
    const t = card && card.dataset && card.dataset.entries;
    if (!t) return null;
    try { return JSON.parse(t); } catch (e) { return null; }
  };
  // the entries a find passes a card by that the card does not draw (*Matches TD-n*): none where the lead and the top
  // hold every word
  AO.qMatched = (entries, lead, find) => {
    const words = String(find || "").split(/\s+/).filter(Boolean).map(AO.qWord);
    if (!words.length || !entries) return [];
    const shown = entries.filter((e, i) => i === 0 || e.q === lead), rest = entries.filter((e) => !shown.includes(e));
    const has = (es, w) => AO.qFinds(w, AO.qFindText(es.map((e) => ({ qid: e.q, title: e.t }))));
    if (words.every((w) => has(shown, w))) return [];
    return rest.filter((e) => words.some((w) => has([e], w) && !has(shown, w)));
  };
  // a unit's key: an item's `data-msg`, a row's `data-qid`
  AO.qUnitKey = (u) => (u.dataset.msg ? "m:" + u.dataset.msg : "r:" + u.dataset.qid);
  const Q_UNITS = ".mailrow[data-msg], .qrow[data-qid]";
  // a copy read as cards: each card by its id — its group, whether the picks hide it, its units by block in order —
  // the cards' order down the page, and Up next's order (`data-upnext`)
  // the stubs on a copy (§4.5 screen 12 *Up next* and *Waiting*: *Only what is shown*, TD-3246, TD-3330): Waiting's on
  // `#qwaiting`' `data-wpast`, one per card past its tenth, then Up next's on `#qcards`' `data-past`, one per card past
  // its thirtieth — `{id, ids, done, msgs, repos, status, director, keys}`, each marked with its `group` — or null where
  // the copy carries neither, a whole page
  AO.Q_STUBS = [["waiting", "#qwaiting", "wpast", "waiting"], ["up_next", "#qcards", "past", "upnext"]];
  AO.qPast = (root) => {
    let any = false;
    const out = [];
    AO.Q_STUBS.forEach(([group, sel, attr]) => {
      const q = root && root.querySelector(sel);
      if (!q || q.dataset[attr] === undefined) return;
      any = true;
      let p = [];
      try { p = JSON.parse(q.dataset[attr] || "[]"); } catch (e) { p = []; }
      if (Array.isArray(p)) p.filter((x) => x && x.id).forEach((x) => out.push({ ...x, group }));
    });
    return any ? out : null;
  };
  // a stubbed group's whole order on a copy: `data-waiting` or `data-upnext`
  AO.qOrderOf = (root, group) => {
    const [, sel, , attr] = AO.Q_STUBS.find((x) => x[0] === group) || [];
    const q = sel && root && root.querySelector(sel);
    try { return JSON.parse((q && q.dataset[attr]) || "[]"); } catch (e) { return []; }
  };
  AO.qRankOf = (root) => {
    const q = root && root.querySelector("#qcards");
    try { return JSON.parse((q && q.dataset.uprank) || "[]"); } catch (e) { return []; }
  };
  // Recently completed's line stubs on a copy (§4.5 screen 12 *Recently completed*, TD-3331): `.qdone`'s `data-dpast`,
  // one per line of the window past its newest thirty — `{key, ids, n, repos, w}`, newest first — or null where the
  // copy draws the window whole. A line stub is no card: no model, comparison or order holds it
  AO.qLinePast = (root) => {
    const q = root && root.querySelector("#qcompleted .qdone");
    if (!q || q.dataset.dpast === undefined) return null;
    let p = [];
    try { p = JSON.parse(q.dataset.dpast || "[]"); } catch (e) { p = []; }
    return Array.isArray(p) ? p.filter((x) => x && x.key) : [];
  };
  // a stubbed copy: any group cut, Up next, Waiting or the completed lines (*A page is cut or whole as one*)
  AO.qStubbed = (root) => AO.qPast(root) !== null || AO.qLinePast(root) !== null;
  // `stubOff(stub)`: whether the picks hide a stub (TD-3246), which only the Queue's own closure can judge
  AO.qModel = function (root, stubOff) {
    const cards = new Map();
    let order = [];
    (root ? [...root.querySelectorAll(".qgroup .qcard[data-card]")] : []).forEach((c) => {
      const id = c.dataset.card;
      if (cards.has(id)) return;  // a card drawn twice is read once, where it is first
      const g = c.closest(".qgroup"), units = {}, done = new Set();
      [...c.querySelectorAll(Q_UNITS)].filter((u) => u.closest(".qcard") === c).forEach((u) => {
        const b = AO.qBlockOf(u), k = AO.qUnitKey(u);
        (units[b] = units[b] || []).push(k);
        // a row whose entry was archived: in the card's ✓ n done fold, or drawn `archived` where it was
        if (b === "done" || u.classList.contains("archived")) done.add(k);
      });
      // a ticket card draws no rows: its entries after the top are read as rows' units are
      (AO.qEntries(c) || []).slice(1).forEach((e) => {
        const b = e.d ? "done" : "rows", k = "r:" + e.q;
        (units[b] = units[b] || []).push(k);
        if (e.d) done.add(k);
      });
      const head = [...c.children].find((x) => x.classList.contains("qhead"));
      // its open members (`data-ids`), and every entry it holds — its top and its rows — for a re-top's match
      const ids = String(c.dataset.ids || "").split(" ").filter(Boolean), holds = new Set([id, ...ids]);
      Object.values(units).forEach((ks) => ks.forEach((k) => { if (k.startsWith("r:")) holds.add(k.slice(2)); }));
      cards.set(id, { id, group: g ? g.dataset.group : "", off: c.classList.contains("qoff"), units, done,
        headDone: !!(head && head.getAttribute("data-done") !== null), ids: ids.length ? ids : [id], holds,
        newTop: c.dataset.newtop || "", lead: c.dataset.lead || "" });
      order.push(id);
    });
    // Up next's two orders: the drawn one (`data-upnext`) and the key order (`data-uprank`), which a card's place in
    // Up next is read in, so a claim moving later cards a turn earlier is no news (§4.5 *The bar compares key orders*)
    const upnext = AO.qOrderOf(root, "up_next"), waiting = AO.qOrderOf(root, "waiting"), uprank = AO.qRankOf(root);
    // a stub is an undrawn card of its copy, in its group at its place in that group's order (`data-upnext`,
    // `data-waiting`; TD-3246, TD-3330): its values its status and director flag, its archived rows its `done`, its
    // open members and those rows what a re-top matches by
    const past = AO.qPast(root) || [];
    past.forEach((s) => {
      if (cards.has(s.id)) return;
      const ids = (s.ids || []).length ? [...s.ids] : [s.id];
      cards.set(s.id, { id: s.id, group: s.group || "up_next", off: !!(stubOff && stubOff(s)), units: {}, done: new Set((s.done || []).map((x) => "r:" + x)),
        headDone: false, ids, holds: new Set([s.id, ...ids, ...(s.done || [])]), newTop: "", stub: s });
    });
    if (past.length) {  // Waiting and Up next are the page's last groups: a stubbed one's cards and stubs in its order
      const inG = (g) => (id) => cards.get(id).group === g, late = (id) => inG("waiting")(id) || inG("up_next")(id);
      const seg = (g, whole) => {
        if (!past.some((x) => (x.group || "up_next") === g)) return order.filter(inG(g));
        const rank = new Set(whole);
        return [...whole.filter((id) => cards.has(id) && inG(g)(id)), ...order.filter((id) => inG(g)(id) && !rank.has(id))];
      };
      order = [...order.filter((id) => !late(id)), ...seg("waiting", waiting), ...seg("up_next", upnext)];
    }
    if (uprank.length) {  // Up next's cards of `order`, in their key order, in the places Up next holds there
      const up = (id) => cards.get(id).group === "up_next", at = new Map(uprank.map((id, i) => [id, i]));
      const pos = (id) => (at.has(id) ? at.get(id) : uprank.length);
      const keyed = order.filter(up).sort((a, b) => pos(a) - pos(b));
      let i = 0;
      order = order.map((id) => (up(id) ? keyed[i++] : id));
    }
    return { cards, order, upnext, uprank, waiting };
  };
  // A card is the same card across the copies by its id, or by **a re-top** (§4.5 screen 12 *The page holds still*):
  // a drawn card whose id is no card's in the reading is the reading's card holding any of its open members as its
  // top or a row, where no drawn card has that card's id. Pairs are taken greedily, best first — most shared open
  // members, then the better key (the reading's order), then the drawn order — each card used once. A drawn card
  // left over that a reading card holds members of has **joined** it (the one sharing most; a re-top's card too).
  // `retop` and `joined` map a drawn card's id to the reading card's.
  AO.qMatch = function (drawn, reading) {
    const retop = new Map(), joined = new Map();
    const at = new Map(reading.order.map((id, i) => [id, i])), dat = new Map(drawn.order.map((id, i) => [id, i]));
    const shared = (d, r) => d.ids.filter((x) => r.holds.has(x)).length;
    const lost = drawn.order.filter((id) => !reading.cards.has(id));
    const pairs = [];
    lost.forEach((did) => reading.cards.forEach((r, rid) => {
      if (drawn.cards.has(rid)) return;
      const n = shared(drawn.cards.get(did), r);
      if (n) pairs.push({ did, rid, n });
    }));
    pairs.sort((a, b) => b.n - a.n || at.get(a.rid) - at.get(b.rid) || dat.get(a.did) - dat.get(b.did));
    const used = new Set();
    pairs.forEach((p) => { if (!retop.has(p.did) && !used.has(p.rid)) { retop.set(p.did, p.rid); used.add(p.rid); } });
    lost.filter((did) => !retop.has(did)).forEach((did) => {
      const d = drawn.cards.get(did);
      let best = null, bn = 0;
      reading.order.forEach((rid) => { const n = shared(d, reading.cards.get(rid)); if (n > bn) { best = rid; bn = n; } });
      if (best && (drawn.cards.has(best) || used.has(best))) joined.set(did, best);
    });
    return { retop, joined };
  };
  // the indices of a longest increasing run of `xs`: the cards that kept their places, so one card moving counts once
  AO.qLis = function (xs) {
    const tails = [], prev = new Array(xs.length).fill(-1);
    xs.forEach((x, i) => {
      let lo = 0, hi = tails.length;
      while (lo < hi) { const m = (lo + hi) >> 1; if (xs[tails[m]] < x) lo = m + 1; else hi = m; }
      if (lo > 0) prev[i] = tails[lo - 1];
      tails[lo] = i;
    });
    const keep = new Set();
    for (let i = tails.length ? tails[tails.length - 1] : -1; i >= 0; i = prev[i]) keep.add(i);
    return keep;
  };
  // The difference between the drawn copy and the latest reading (§4.5 screen 12 *Places wait*, the bar): each card
  // counted once, in the first part it fits — *asks* (Decide or Do items not drawn in the block the reading holds them
  // in; the part counts items), *done* (a drawn card that left the page or went to Recently completed), *moved*, *new*.
  // A card the picks hide, or in a folded group, in both copies counts nothing. `gone` lists the drawn units the
  // reading no longer holds in their blocks — never one the person's own press answered (`own(key)`); `same` the
  // cards whose group and units are as drawn, whose values a patch may draw whole. A re-topped card is the reading's
  // card under the reading's id (`retop`, drawn id → reading id; its units and `same` are keyed by the new id), its
  // new top's drawn row neither *gone* nor patched, a place change; a card that **joined** another is *done*, its
  // units *gone* where the card it joined does not hold them in their block, and the card it joined *moved*.
  // `ownLive(key)`, the same press while its keep is live, is asked of an item the reading holds and the drawn copy does
  // not: past its minute the item is counted as any arriving (TD-3364). None given, `own` answers both.
  AO.qDiff = function (drawn, reading, folded, own, ownLive) {
    folded = folded || new Set(); own = own || (() => false); ownLive = ownLive || own;
    const hidden = (c) => c.off || folded.has(c.group);
    const out = { asks: 0, done: 0, moved: 0, new: 0, gone: [], doneUnits: [], doneHeads: [], same: new Set(),
      retop: [], joined: [] };
    const askCards = new Set(), m = AO.qMatch(drawn, reading), byNew = new Map();
    // the Decide and Do keys the drawn copy names, on a card or a stub (*Asks past the thirty*, TD-3246)
    const keysOf = (c) => (c.stub ? (c.stub.keys || []).map((k) => "m:" + k) : Q_BLOCKS.flatMap((b) => c.units[b] || []));
    const drawnKeys = new Set();
    drawn.cards.forEach((d) => keysOf(d).forEach((k) => drawnKeys.add(k)));
    out.asStub = [];
    m.retop.forEach((rid, did) => { byNew.set(rid, did); out.retop.push([did, rid]); });
    m.joined.forEach((rid, did) => out.joined.push([did, rid]));
    const rid = (id) => m.retop.get(id) || id;  // a drawn card's id in the reading
    const joinedTo = new Set(m.joined.values());
    reading.cards.forEach((r, id) => {
      const d = drawn.cards.get(byNew.has(id) ? byNew.get(id) : id);
      if (hidden(r) && (!d || hidden(d))) return;
      let n = 0;
      // a stub's keys are new only where nothing drawn names them; a card the drawn copy has as a stub, those the
      // stub does not name (TD-3246)
      if (r.stub) keysOf(r).forEach((k) => { if (!ownLive(k) && !drawnKeys.has(k)) n++; });
      else Q_BLOCKS.forEach((b) => (r.units[b] || []).forEach((k) => {
        if (!k.startsWith("m:") || ownLive(k)) return;
        if (d && d.stub ? !keysOf(d).includes(k) : !(d && (d.units[b] || []).includes(k))) n++;
      }));
      if (n) { out.asks += n; askCards.add(id); }
    });
    // the places kept are read among the cards that keep their group: a card changing group is counted for that alone
    const both = drawn.order.filter((id) => reading.cards.has(rid(id)) && reading.cards.get(rid(id)).group === drawn.cards.get(id).group);
    const at = new Map(reading.order.map((id, i) => [id, i]));
    const kept = AO.qLis(both.map((id) => at.get(rid(id))));
    const stayed = new Set(both.filter((id, i) => kept.has(i)));
    drawn.cards.forEach((d, did) => {
      const id = rid(did), r = reading.cards.get(id), into = m.joined.has(did) ? reading.cards.get(m.joined.get(did)) : null;
      const left = !r || (r.group === "completed" && d.group !== "completed");
      // a stub (TD-3246): *done* where its card left, *moved* where the reading draws it, nothing while a stub in both
      if (d.stub) {
        if (left) { if (!hidden(d) && !askCards.has(id)) out.done++; return; }
        // (a stub in both that changed group, Waiting's to Up next's, has moved too; TD-3330)
        if ((!r.stub || r.group !== d.group) && !(hidden(d) && hidden(r)) && !askCards.has(id)) out.moved++;
        return;
      }
      // a drawn card the reading has as a stub has moved: its values are the stub's — its archived rows *done*, a
      // Decide or Do item it no longer names *gone* — and nothing else of it waits but for Refresh
      if (r && r.stub) {
        const sk = keysOf(r);
        Object.entries(d.units).forEach(([b, ks]) => ks.forEach((k) => {
          if (k.startsWith("r:") && r.done.has(k) && !(d.done || new Set()).has(k)) out.doneUnits.push([id, k]);
          else if (Q_BLOCKS.includes(b) && k.startsWith("m:") && !sk.includes(k) && !own(k)) out.gone.push([id, k]);
        }));
        out.asStub.push([did, id]);
        if (!(hidden(d) && hidden(r)) && !askCards.has(id)) out.moved++;
        return;
      }
      // a re-top's new top, drawn as a row: neither *gone* nor patched, it keeps its place until Refresh — in the
      // re-read that re-tops the card and every one after it (`data-newtop`, which only a whole draw takes away)
      const newTop = id !== did ? "r:" + id : d.newTop ? "r:" + d.newTop : "";
      let gone = 0, shape = !left && r.group === d.group && !newTop;
      const rDone = (r && r.done) || new Set(), dDone = d.done || new Set();
      Object.entries(d.units).forEach(([b, ks]) => ks.forEach((k) => {
        // a row whose entry was archived since it was drawn is *done* where it stands, not *gone* (its move into
        // the ✓ n done fold waits); a card that left draws its items and rows *gone*
        if (!left && rDone.has(k) && !dDone.has(k)) { out.doneUnits.push([id, k]); gone++; shape = false; return; }
        // a row drawn done already that the reading moved into the fold is a place change of the card, not *gone*
        if (!left && rDone.has(k) && dDone.has(k) && !(r.units[b] || []).includes(k)) { gone++; shape = false; return; }
        if (k === newTop && !left) { gone++; return; }
        // a joined card's unit the card it joined holds in the same block is still held
        if (left && into && (into.units[b] || []).includes(k)) return;
        if (left || !(r.units[b] || []).includes(k)) { if (!own(k)) { out.gone.push([id, k]); gone++; } shape = false; }
      }));
      // its header's top entry archived while the card keeps it as its top: *done*, its controls hidden
      if (!left && r.headDone && !d.headDone) { out.doneHeads.push(id); gone++; shape = false; }
      if (left) { if (!hidden(d) && !askCards.has(id)) out.done++; return; }
      // an item or a row arriving, or the order inside a block changing, is a place of the card — never the person's
      // own press (`own(key)`), whose consequences inside its card drew at once: a lagging re-read that still holds
      // the item the press took off is not a place change, though the card is no longer as drawn (`same`)
      let inside = false;
      Object.entries(r.units).forEach(([b, ks]) => {
        const mine = d.units[b] || [];
        if (ks.some((k) => !mine.includes(k) && ownLive(k))) shape = false;
        if (ks.some((k) => !mine.includes(k) && !ownLive(k))) inside = true;
        const common = ks.filter((k) => mine.includes(k) && !own(k)), was = mine.filter((k) => ks.includes(k) && !own(k));
        if (common.join(" ") !== was.join(" ")) inside = true;
      });
      // a ticket card headed by another entry: its heading waits for Refresh, counted as a move (TD-3494)
      if (d.lead && r.lead && d.lead !== r.lead) inside = true;
      if (inside) shape = false;
      if (shape && Object.keys(d.units).length === Object.keys(r.units).length) out.same.add(id);
      if ((hidden(d) && hidden(r)) || askCards.has(id)) return;
      if (d.group !== r.group || hidden(d) !== hidden(r) || !stayed.has(did) || gone || inside || joinedTo.has(id)) out.moved++;
    });
    reading.cards.forEach((r, id) => {
      if (!drawn.cards.has(id) && !byNew.has(id) && !hidden(r) && !askCards.has(id) && r.group !== "completed") out.new++;
    });
    return out;
  };
  // the bar's words for a difference, in the design's order; none while nothing waits
  AO.qBarParts = (d) => {
    const s = (n) => (n === 1 ? "" : "s"), parts = [];
    if (d.asks) parts.push(`${d.asks} new ask${s(d.asks)} for you`);
    if (d.done) parts.push(`${d.done} done`);
    if (d.moved) parts.push(`${d.moved} card${s(d.moved)} moved`);
    if (d.new) parts.push(`${d.new} new`);
    return parts;
  };
  // *gone — refresh* on a unit the reading no longer holds where it is drawn, or taken off again (§4.5a *Queue card:
  // gone — refresh*): its controls hidden in their place, its links kept, its height kept
  // `word` *done* marks a row whose entry was archived (§4.5 screen 12 *Values are patched in place*): drawn as
  // *gone* is, and withdrawn the same way
  // `href` draws the word's last part as a link (a card's page's *gone — now on <card> ›*, TD-1762), `word` its text
  AO.qGone = function (u, on, word, href) {
    word = word || "gone — refresh";
    u.classList.toggle("qgone", on);
    let w = [...u.querySelectorAll(".qgonew")].find((x) => x.closest(Q_UNITS) === u);
    const linked = (x) => (x.querySelector("a") ? x.querySelector("a").getAttribute("href") : "");
    if (on && w && (w.textContent !== word || linked(w) !== (href || ""))) { w.remove(); w = null; }
    if (on && !w) {
      w = document.createElement("span"); w.className = "qgonew"; w.textContent = word;
      if (href) {
        const cut = word.indexOf("now on ") + "now on ".length, a = document.createElement("a");
        a.href = href; a.textContent = word.slice(cut); w.textContent = word.slice(0, cut); w.appendChild(a);
      }
      if (word.startsWith("gone")) w.setAttribute("title", AO.QGONE_TITLE || "");
      // in the controls' own line, where they were; a unit with none draws it at its line's end
      const line = [...u.querySelectorAll(".sugg")].find((x) => x.closest(Q_UNITS) === u);
      if (line) line.prepend(w); else u.appendChild(w);
    }
    if (!on && w) w.remove();
  };
  // ---- The Queue's promote line (§4.5a *Queue page, Recently completed: promote line*, TD-2406) ----
  // A keyed line (`.qpromote[data-qid="promote-<repo>"]`), no card: its words and its button's commit are values,
  // patched by key and held while the pointer, the focus or an open menu is on it; its arrival is *new* in the bar
  // and its leaving *done*, the line drawn *gone — refresh* until Refresh — never a leaving its own press caused,
  // which keeps the press's drawing until Refresh draws the reading without it. Nothing is counted while Recently
  // completed is folded. A press is kept by key and commit (`AO.qPromoted`): only on a line whose `data-sha` is the
  // pressed commit, and let go once a reading no longer offers that commit — the reading drops the line (its own
  // leaving: the drawn line keeps the press's drawing, marked `data-qpleft`, and is never counted) or offers another
  // commit, whose line is patched in as a value. A refusal is kept the same way (`AO.qPromoteRefusals`), by key and
  // commit, and drawn again on the line a re-read puts in, until a press on it is accepted or it offers another commit.
  AO.qPromoted = {};
  AO.qPromoteRefusals = {};
  const promoteIn = (root, k) => (root ? root.querySelector(`.qpromote[data-qid="${CSS.escape(k)}"]`) : null);
  const promoteSha = (el) => (el && el.dataset.sha) || "";
  // before a patch: each kept press against the reading — kept where the reading still offers its commit, else let
  // go, its drawn line marked as its own leaving where the reading has no line for it; returns the keys whose leaving
  // its own press caused, for `AO.qPromoteDiff`
  AO.qPromoteSettle = function (drawn, reading) {
    Object.keys(AO.qPromoted).forEach((k) => {
      const r = promoteIn(reading, k), el = promoteIn(drawn, k);
      if (r && promoteSha(r) === AO.qPromoted[k].sha) return;
      if (!r && el) el.dataset.qpleft = "1";
      delete AO.qPromoted[k];
    });
    return (k) => { const el = promoteIn(drawn, k); return !!el && el.dataset.qpleft === "1"; };
  };
  AO.qPromoteDiff = function (drawn, reading, folded, own) {
    own = own || (() => false);
    const keys = (root) => (root ? [...root.querySelectorAll(".qpromote[data-qid]")].map((x) => x.dataset.qid) : []);
    const a = keys(drawn), b = new Set(keys(reading));
    const gone = a.filter((k) => !b.has(k) && !own(k));
    const out = { new: 0, done: 0, gone };
    if (folded) return out;
    out.new = [...b].filter((k) => !a.includes(k)).length;
    out.done = gone.length;
    return out;
  };
  const promoteLine = (k) => document.querySelector(`.qpromote[data-qid="${CSS.escape(k)}"]`);
  // *gone — refresh* on a line the reading dropped (a gone row's words and look, §4.5a *Queue card: gone — refresh*):
  // its button hidden in its place, its height kept; taken off again where a later reading holds it
  AO.qPromoteGone = function (el, on) {
    if (!el) return;
    el.classList.toggle("qgone", on);
    let w = [...el.children].find((x) => x.classList.contains("qgonew"));
    if (on && !w) {
      w = document.createElement("span"); w.className = "qgonew"; w.textContent = "gone — refresh";
      w.setAttribute("title", "The home no longer offers this commit; Refresh takes the line away.");
      el.appendChild(w);
    }
    if (!on && w) w.remove();
  };
  // its own press, drawn at once: the button hidden, *promoting `<sha7>` · started <t>* in its place
  AO.qPromoteDraw = function (el, f) {
    if (!el || !f) return;
    const act = el.querySelector(".qpact");
    if (act) act.hidden = true;
    let w = el.querySelector(".qppress");
    if (!w) { w = document.createElement("span"); w.className = "qsub qppress"; el.appendChild(w); }
    w.textContent = `promoting ${f.sha.slice(0, 7)} · started `;
    const t = document.createElement("span"); t.className = "localtime"; t.dataset.at = f.at; t.textContent = f.at;
    try { if (f.at) t.textContent = new Date(f.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch (e) { /* the instant as sent */ }
    w.appendChild(t);
    const r = el.querySelector(".qprefused"); if (r) r.remove();
    AO.qPromoteGone(el, false);
  };
  AO.qPromotePressed = function (k, sha, at) {
    delete AO.qPromoteRefusals[k];
    AO.qPromoted[k] = { sha, at };
    AO.qPromoteDraw(promoteLine(k), AO.qPromoted[k]);
  };
  const drawRefusal = (el, words) => {
    let w = el.querySelector(".qprefused");
    if (!w) { w = document.createElement("span"); w.className = "qprefused warnish"; el.appendChild(w); }
    w.textContent = words;
  };
  AO.qPromoteRefused = function (k, words) {
    const el = promoteLine(k); if (!el) return;
    AO.qPromoteRefusals[k] = { sha: promoteSha(el), words };
    drawRefusal(el, words);
  };
  // a line a re-read put in: its kept refusal drawn again where it still offers the refused commit, else let go
  AO.qPromoteRestore = function (el) {
    const k = el && el.dataset.qid, f = k && AO.qPromoteRefusals[k];
    if (!f) return;
    if (promoteSha(el) === f.sha) drawRefusal(el, f.words); else delete AO.qPromoteRefusals[k];
  };
  // after a whole draw: a press still kept draws on its line where the reading still offers its commit, and is let
  // go where not; each line's kept refusal is drawn again
  AO.qPromoteReapply = function (root) {
    Object.keys(AO.qPromoted).forEach((k) => {
      const el = promoteIn(root, k);
      if (el && promoteSha(el) === AO.qPromoted[k].sha) AO.qPromoteDraw(el, AO.qPromoted[k]); else delete AO.qPromoted[k];
    });
    if (root) root.querySelectorAll(".qpromote[data-qid]").forEach((el) => { if (!AO.qPromoted[el.dataset.qid]) AO.qPromoteRestore(el); });
  };
  // a card's header whose top entry was archived while the card keeps it as its top: *done*, its controls hidden,
  // **Its own page** (a link) staying
  // (`word` *gone* on a card's page whose id left, TD-1762)
  AO.qHeadDone = function (head, on, word) {
    word = word || "done";
    head.classList.toggle("qheaddone", on);
    const right = head.querySelector(":scope > .qmain > .qright");
    let w = right && [...right.children].find((x) => x.classList.contains("qgonew"));
    if (on && w && w.textContent !== word) { w.remove(); w = null; }
    if (on && right && !w) { w = document.createElement("span"); w.className = "qgonew"; w.textContent = word; right.prepend(w); }
    if (!on && w) w.remove();
  };
  // A re-top's keys, rewritten at once even on a held card (§4.5 screen 12 *The page holds still*): `el` is the drawn
  // card, `r` the reading's card it is. Its id and members, its header's `data-qid` and anchor, its place in the
  // drawn `data-upnext`, its folds' keys (the page's and the stored `qfold`), and the Start / Open session buttons'
  // `data-card`; the words and pills shown — and those buttons' `data-ref` / `data-repo` — are values, and wait
  AO.qRetop = function (el, r, root) {
    const from = el.dataset.card, to = r.dataset.card;
    if (!from || from === to) return;
    el.dataset.card = to; el.dataset.ids = r.dataset.ids || to; el.dataset.newtop = to;
    // a press still out on the card (its keep, TD-1461) follows it
    if (AO.inflight["qcard:" + from] && !AO.inflight["qcard:" + to]) {
      AO.inflight["qcard:" + to] = AO.inflight["qcard:" + from]; delete AO.inflight["qcard:" + from];
    }
    const head = [...el.children].find((x) => x.classList.contains("qhead"));
    const rhead = [...r.children].find((x) => x.classList.contains("qhead"));
    if (head && rhead) { head.dataset.qid = rhead.dataset.qid; if (rhead.id) head.id = rhead.id; else head.removeAttribute("id"); }
    [...el.querySelectorAll("[data-card]")].forEach((b) => { if (b.dataset.card === from) b.dataset.card = to; });
    [...el.querySelectorAll("details[data-fold]")].forEach((d) => {
      const k = d.dataset.fold;
      if (k === from || k.startsWith(from + ":")) d.dataset.fold = to + k.slice(from.length);
    });
    if (AO.foldsRekey) AO.foldsRekey(from, to);
    // its link to its own page, **Its own page** (TD-1763, TD-1808)
    const was = "/card/" + encodeURIComponent(from), now = "/card/" + encodeURIComponent(to);
    [...el.querySelectorAll("a[data-cardhref]")].forEach((a) => {
      const h = a.getAttribute("href") || "";
      if (h === was || h.startsWith(was + "?")) a.setAttribute("href", now + h.slice(was.length));
    });
    const folded = store.get("qfold", []);
    if (folded.includes(from)) store.set("qfold", [...new Set(folded.map((x) => (x === from ? to : x)))]);
    // its place in its group's whole order, Up next's or Waiting's (TD-3330)
    AO.qRename(root, from, to);
  };
  // an id changed in one of a copy's orders is changed in the others, in its place in each: Up next's drawn and key
  // orders, and Waiting's (§4.5 screen 12 *The page holds both orders*)
  AO.qRename = function (root, from, to) {
    [["#qcards", "upnext"], ["#qcards", "uprank"], ["#qwaiting", "waiting"]].forEach(([sel, attr]) => {
      const q = root && root.querySelector(sel);
      if (!q || q.dataset[attr] === undefined) return;
      let up = [];
      try { up = JSON.parse(q.dataset[attr] || "[]"); } catch (e) { up = []; }
      if (up.includes(from)) q.dataset[attr] = JSON.stringify(up.map((x) => (x === from ? to : x)));
    });
  };
  // a drawn card's status and director flag patched from its stub (§4.5 screen 12 *Up next*: *Only what is shown*,
  // TD-3246): its `data-status` and status class, and the status word as the header draws it — *Needs you* where it
  // has no Decide or Do item, *steer* or *stalled*, or Up next's and Waiting's other words
  AO.qStatusPatch = function (el, status, director, stalled) {
    status = status || "";
    const was = el.dataset.status || "";
    if (director) el.dataset.director = ""; else delete el.dataset.director;
    if (was === status && AO.qStalledKey(el) === AO.qStubStalledKey(status, stalled)) return;
    el.dataset.status = status;
    el.classList.remove("st-" + was.replace(/ /g, "-")); el.classList.add("st-" + status.replace(/ /g, "-"));
    if (el.classList.contains("tkt")) return;  // a ticket says it in its block, patched from the reading
    const head = [...el.children].find((x) => x.classList.contains("qhead"));
    const right = head && head.querySelector(".qright");
    if (!right) return;
    [...right.children].filter((x) => x.classList.contains("qstatus") && !x.classList.contains("s-waits")).forEach((x) => x.remove());
    // a *stalled* that opens its holder keeps the server's link and title (§4.5a *Queue card: stalled's hover*)
    const w = document.createElement(status === "stalled" && stalled && stalled.id ? "a" : "span");
    if (w.tagName === "A") { w.setAttribute("href", "/focus/" + encodeURIComponent(stalled.id)); w.setAttribute("title", stalled.title || ""); }
    if (status === "needs you") { if (el.classList.contains("wants")) return; w.className = "qstatus needsyou"; w.textContent = "Needs you"; }
    else if (status === "steer" || status === "stalled" || (status && !el.classList.contains("g-in_progress") && !right.querySelector(".s-waits"))) {
      w.className = "qstatus s-" + status.replace(/ /g, "-"); w.textContent = status;
    } else return;
    right.appendChild(w);
  };
  // a drawn card's *stalled* link as one key, its holder's id and its title (§4.5 *The page holds still*, TD-3421): ""
  // where its status is no link; and the same key from a stub's status and `stalled`
  AO.qStalledKey = function (el) {
    const head = [...el.children].find((x) => x.classList.contains("qhead"));
    const a = head && head.querySelector(".qright a.qstatus.s-stalled");
    if (!a) return "";
    let id = (a.getAttribute("href") || "").replace(/^\/focus\//, "");
    try { id = decodeURIComponent(id); } catch (e) { /* kept as drawn */ }
    return id + "\n" + (a.getAttribute("title") || "");
  };
  AO.qStubStalledKey = (status, stalled) => (status === "stalled" && stalled && stalled.id ? stalled.id + "\n" + (stalled.title || "") : "");
  // an age, as the bar says it: *12 s ago*, *3 min ago*, *2 h ago*
  AO.qAge = (ms) => { const s = Math.max(0, Math.round(ms / 1000)); return s < 60 ? `${s} s ago` : s < 3600 ? `${Math.floor(s / 60)} min ago` : `${Math.floor(s / 3600)} h ago`; };
  AO.QGONE_TITLE = "This item was answered or closed elsewhere; Refresh takes it away.";

  // The Queue's cards wherever they are drawn (design §4.5a *Queue page: card*, *Queue page, Up next:
  // grip / ⤒ ↑ ↓*; the Queue page, TD-771, and the Repo page's Technical debt, TD-770): a press on a
  // card's header folds or opens it, which this browser remembers; an Up next card moves by its grip or
  // ⤒ ↑ ↓, at once on the page, and back with the home's reason in `#qwhy` when it refuses. Up next's key order is
  // the box's `data-uprank`, the whole order whatever the page hides; on the Queue its drawn order, the repos taking
  // turns, is `data-upnext`.
  // `still`, on the Queue page (TD-1761): `latest()` the latest reading's key order, `moved(latest)` told of a move
  // sent and the reading's order with it, `refused()` of a refusal — the Repo page's board passes none; `mates()`
  // the Up next cards and stubs as `AO.qArrow` reads them, whose moves then stay among their repo's cards (TD-3504)
  AO.qcards = function (box, still) {
    const foldKey = "qfold";
    function applyFolds() {
      const folded = new Set(store.get(foldKey, []));
      $$(".qcard.hasrows", box).forEach((c) => {
        const f = folded.has(c.dataset.card); c.classList.toggle("folded", f);
        const h = $(".qhead", c); if (h) h.setAttribute("aria-expanded", f ? "false" : "true");
      });
    }
    function toggleFold(card) {
      const folded = new Set(store.get(foldKey, []));
      if (folded.has(card.dataset.card)) folded.delete(card.dataset.card); else folded.add(card.dataset.card);
      store.set(foldKey, [...folded]); applyFolds();
    }
    // the cards' box: the Queue's one `#qcards`, or on the Repo page's board the column the card is in (TD-903)
    const boxOf = (card) => (card && card.closest(".qcards")) || $("#qcards", box);
    const list = (q, attr) => { try { return JSON.parse((q && q.dataset[attr]) || "[]"); } catch (e) { return []; } };
    const upnext = (q) => list(q, "upnext"), uprank = (q) => list(q, "uprank");
    // each box's Up next cards, after its In progress ones, in the order drawn: every column of the board, so a card
    // drawn in two columns moves in both (TD-903). `rank` is the key order; on the Queue the drawn order is its turns,
    // and the drawn cards' numbers are counted again from it (`drawn` given: a refusal's put-back)
    function placeCards(rank, drawn) {
      $$(".qcards", box).forEach((q) => {
        const cards = still && still.mates ? still.mates() : null;
        const order = drawn || (cards ? AO.qTurns(rank.map((id) => ({ id, repos: (cards.get(id) || {}).repos || [] }))) : rank);
        const ups = $$(".qcard[data-up]", q), at = (c) => order.indexOf(c.dataset.card);
        let after = ups.length ? ups[0].previousElementSibling : null;
        ups.sort((a, b) => at(a) - at(b)).forEach((c) => { if (after) after.after(c); else q.prepend(c); after = c; });
        q.dataset.uprank = JSON.stringify(rank);
        if (!cards) return;
        q.dataset.upnext = JSON.stringify(order);
        const nums = AO.qNumbers(rank, cards);
        ups.forEach((c) => AO.qRenumber(c, nums.get(c.dataset.card) || []));
      });
    }
    const reduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    const mates = !!(still && still.mates);
    const touch = () => typeof matchMedia === "function" && matchMedia("(hover: none)").matches;
    const upCards = () => $$("#qcards > .qcard[data-up]", box);
    // each arrow disabled where no mate lies its way, and a card with no mate the picks show draws no grip
    function mark() {
      if (!mates) return;
      const order = uprank($("#qcards", box)), cards = still.mates();
      upCards().forEach((c) => {
        const id = c.dataset.card, can = {};
        ["top", "up", "down"].forEach((how) => {
          can[how] = !!AO.qArrow(order, cards, id, how);
          $$(`.qmove[data-move="${how}"]`, c).forEach((b) => { if (b.disabled === can[how]) b.disabled = !can[how]; });
        });
        c.classList.toggle("qnomate", !can.up && !can.down);
        // a touch screen's ⋯ draws no ↑ and ↓, so its mark names none
        const more = touch() && $(".qhead .qright > details.qdots > summary", c);
        if (more) ["title", "aria-label"].forEach((a) => more.setAttribute(a, (more.getAttribute(a) || "").replace(/(, | · )Move (up|down)/g, "")));
      });
    }
    // the cards slide from where they stood (`was`: id → top) to where they are. A sliding card takes no press: it
    // is painted over the `pressed` one on its way past, where a quick second tap would move it instead
    function slide(was, pressed) {
      if (reduced()) return;
      upCards().forEach((c) => {
        const d = was.has(c.dataset.card) ? was.get(c.dataset.card) - c.getBoundingClientRect().top : 0;
        if (Math.abs(d) <= 1 || !c.animate) return;
        const a = c.qslide = c.animate([{ transform: `translateY(${d}px)` }, { transform: "none" }], { duration: 200, easing: "ease" });
        if (c === pressed) return;
        c.style.pointerEvents = "none";
        a.onfinish = a.oncancel = () => { if (c.qslide === a) c.style.pointerEvents = ""; };
      });
    }
    // a slide still running ends before the cards are moved again, so their places are read where the page lays them
    const settle = () => upCards().forEach((c) => {
      if (c.qslide) { c.qslide.cancel(); c.qslide = null; c.style.pointerEvents = ""; }
    });
    // after a press the focus stays on the control pressed; disabled now, the other arrow beside it, and the ⋯ where
    // that is disabled too or the press was ⤒ (§4.5 *A second press is on the same card*)
    function refocus(card, pressed) {
      if (!pressed) return;
      const how = pressed.dataset.move, other = how === "up" ? "down" : "up";
      const beside = how === "top" ? null : $(`.qmove[data-move="${other}"]`, pressed.parentElement);
      const to = !pressed.disabled ? pressed : beside && !beside.disabled ? beside : $(".qhead .qdots > summary", card);
      if (to) to.focus({ preventScroll: true });
    }
    // `how` "top" / "up" / "down" (an arrow, `pressed` its button) or `{before}` / `{after}` (a drop)
    async function moveCard(card, how, pressed) {
      // on a Repo page the neighbours are the repo's own (`data-scope`, TD-901) in the card's column (TD-903):
      // the Up next cards that column draws
      const q = boxOf(card), scope = (q && q.dataset.scope) || "", before = uprank(q), drawnBefore = upnext(q);
      const drawn = new Set($$(".qcard[data-up]", q).map((c) => c.dataset.card));
      const own = scope ? before.filter((x) => drawn.has(x)) : null;
      const latest = !scope && still && still.latest();
      let way = how, m = null;
      if (mates) {
        const cards = still.mates();
        if (typeof how === "string") way = AO.qArrow(before, cards, card.dataset.card, how);
        if (!way) return;
        // the mate passed is still a stub: the rest is read first (TD-3246), then the press moves
        if (!(cards.get(way.before || way.after) || {}).el) {
          const id = card.dataset.card, sel = pressed && `.qmove[data-move="${how}"]`, inMenu = !!(pressed && pressed.closest(".menu"));
          if (!(await still.rest())) return;  // the read failed: the move is dropped, the line says why
          const again = $(`.qcard[data-up][data-card="${CSS.escape(id)}"]`, box);
          return again ? moveCard(again, how, sel && $$(sel, again).find((b) => !!b.closest(".menu") === inMenu)) : undefined;
        }
      }
      if (scope) m = AO.rankMoveScoped(before, own, card.dataset.card, how);
      else if (mates) {
        const cards = still.mates(), id = card.dataset.card;
        m = AO.qMove(before, latest, cards, id, way, AO.qMovingRepo(before, cards, id));
      }
      if (!m) return;
      const why = $("#qwhy", box); if (why) why.hidden = true;
      // neither drawn neighbour is in the latest reading's Up next: nothing is sent, the card stays (TD-1761)
      if (m.refused) {
        if (why) { why.textContent = `${card.dataset.card.replace(/^.*#/, "")} stays where it was: ${m.refused}`; why.hidden = false; }
        return;
      }
      // the move is drawn in the press's frame and its answer is the refusal's put-back, or none: timed to the frame
      // after the answer either way (§4.5 *Responsiveness*, TD-3191)
      await AO.timePress("rank_move", async (clock) => {
      const was = new Map(upCards().map((c) => [c.dataset.card, c.getBoundingClientRect().top]));
      settle();
      placeCards(m.order);
      mark();
      if (mates) {
        // the pressed card keeps its place on the screen and the others pass it; a drop does not scroll
        if (pressed) window.scrollBy(0, card.getBoundingClientRect().top - was.get(card.dataset.card));
        refocus(card, pressed);
        slide(was, pressed && card);
      }
      if (latest) still.moved(m.latest);
      try {
        const r = await clock.fetch("/api/rank/move", {
          method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ ids: card.dataset.ids.split(" "), prev: m.prev, next: m.next, scope: scope || m.scope }),
        });
        if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (err) {} throw new Error(t); }
        if (latest && still.landed) still.landed();
      } catch (err) {
        const at = new Map(upCards().map((c) => [c.dataset.card, c.getBoundingClientRect().top]));
        settle();
        placeCards(before, scope ? undefined : drawnBefore);
        mark();
        if (mates) slide(at);  // the card goes back, the page stays where it is
        if (latest) still.refused(latest);  // that one card back, in both copies
        if (why) { why.textContent = `${card.dataset.card.replace(/^.*#/, "")} stays where it was: ${err.message}`; why.hidden = false; }
      }
      });
    }
    let dragged = null;
    // the lists a Queue card is dragged over: the whole of them, a faded card included
    const lists = () => $("#queuelists", box) || box;
    const endFade = () => {
      lists().classList.remove("qdg");
      $$(".qcard.qmate", box).forEach((c) => c.classList.remove("qmate"));
    };
    // what a drag of `dragged` reads: its moving repo, its number there, and `others`, that repo's mates drawn in turn
    // and shown, down the page — a mate drawn at another repo's smaller number is no place to drop beside — with `at`,
    // how many of them are drawn above it
    function drag() {
      const cards = still.mates(), id = dragged.dataset.card, q = $("#qcards", box), rank = uprank(q), down = upnext(q);
      const nums = AO.qNumbers(rank, cards), repo = AO.qMovingRepo(rank, cards, id, nums);
      const n = (x) => ((nums.get(x) || []).find(([r]) => r === repo) || [])[1];
      const inTurn = (x) => Math.min(...(nums.get(x) || []).map(([, v]) => v)) === n(x);
      const mates = new Set(repo === null ? [] : AO.qMates(rank, cards, id, repo));
      const others = down.filter((x) => x !== id && mates.has(x) && (cards.get(x) || {}).el && cards.get(x).shown && inTurn(x));
      const mine = down.indexOf(id), at = others.filter((x) => down.indexOf(x) < mine).length;
      return { cards, id, repo, others, at, k: repo === null ? 0 : n(id), ns: others.map(n) };
    }
    // from the drag's start its mates stay as they are and everything else fades where it stands
    function fade(card) {
      const mine = new Set([card.dataset.card, ...drag().others]);
      upCards().forEach((c) => c.classList.toggle("qmate", mine.has(c.dataset.card)));
      lists().classList.add("qdg");
    }
    box.addEventListener("dragstart", (e) => {
      const g = e.target.closest && e.target.closest(".qgrip[draggable]"); if (!g) return;
      dragged = g.closest(".qcard"); dragged.classList.add("dragging");
      try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", dragged.dataset.card); e.dataTransfer.setDragImage(dragged, 12, 12); } catch (err) {}
      // after the drag image is taken
      if (mates && dragged.dataset.up !== undefined) { const d = dragged; setTimeout(() => { if (dragged === d) fade(d); }, 0); }
    });
    const dropOf = (e) => {
      if (!dragged || !e.target.closest) return null;
      if (mates) {  // between the two mates drawn in turn nearest the pointer, wherever in the lists it is
        if (!lists().contains(e.target)) return null;
        const d = drag();
        const mids = d.others.map((x) => { const r = d.cards.get(x).el.getBoundingClientRect(); return r.top + r.height / 2; });
        const spot = d.repo === null ? null : AO.qSpot(d.others, mids, d.ns, d.k, d.at, e.clientY);
        // anywhere in the lists takes the drop, so letting go where nothing changes is no refused drag
        if (!spot) return { way: null };
        const multi = $("#qcards", box).classList.contains("multi");
        return { way: spot.way, card: d.cards.get(spot.way.before || spot.way.after).el, before: !!spot.way.before,
          line: multi ? `${spot.n} in ${d.repo}` : String(spot.n) };
      }
      const c = e.target.closest(".qcard[data-up]");
      if (!c || c === dragged || c.closest(".qcards") !== dragged.closest(".qcards")) return null;  // its own column
      const box2 = c.getBoundingClientRect(), before = e.clientY < box2.top + box2.height / 2;
      return { card: c, before, way: before ? { before: c.dataset.card } : { after: c.dataset.card } };
    };
    const clearDrop = () => $$(".qcard.dropbefore, .qcard.dropafter", box).forEach((c) => {
      c.classList.remove("dropbefore", "dropafter");
      delete c.dataset.dropn;
    });
    box.addEventListener("dragover", (e) => {
      const d = dropOf(e); clearDrop(); if (!d) return;
      e.preventDefault();
      if (!d.way) return;
      d.card.classList.add(d.before ? "dropbefore" : "dropafter");
      if (d.line) d.card.dataset.dropn = d.line;  // the number the card would take, on the line
    });
    box.addEventListener("drop", (e) => {
      const d = dropOf(e); clearDrop(); if (!d) return;
      e.preventDefault(); endFade();
      if (d.way) moveCard(dragged, d.way);
    });
    // the fade ends with the drag, however it ends: a drop, Escape, or let go outside
    box.addEventListener("dragend", () => { clearDrop(); endFade(); if (dragged) dragged.classList.remove("dragging"); dragged = null; });
    box.addEventListener("click", (e) => {
      const mv = e.target.closest(".qmove[data-move]");
      if (mv) return moveCard(mv.closest(".qcard"), mv.dataset.move, mv);
      // a card's header folds it; a link, a button, the grip or an Inbox item in it keeps its own press
      const head = e.target.closest(".qcard.hasrows > .qhead");
      if (head && !e.target.closest("a, button, .qgrip, .qmail, .qsec, details.qdots")) toggleFold(head.closest(".qcard"));
    });
    box.addEventListener("keydown", (e) => {  // a card's header is a button: Enter or Space folds it
      const head = (e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches(".qcard.hasrows > .qhead");
      if (head) { e.preventDefault(); toggleFold(e.target.closest(".qcard")); }
    });
    applyFolds();
    // a draw, a patch, a pick or a move changes which arrows have a mate: elements arriving and leaving, the picks'
    // `qoff` and the stubs, never a clock's words, nor the classes a drag puts on and takes off as the pointer moves
    if (mates && typeof MutationObserver === "function") {
      const DRAG = ["dragging", "dropbefore", "dropafter", "qmate", "qdg"];
      const rest = (names) => (names || "").split(/\s+/).filter((n) => n && !DRAG.includes(n)).join(" ");
      const changes = (m) => m.type !== "attributes"
        ? [...m.addedNodes, ...m.removedNodes].some((n) => n.nodeType === 1)
        : m.attributeName !== "class" || rest(m.oldValue) !== rest(m.target.getAttribute("class"));
      new MutationObserver((ms) => { if (ms.some(changes)) mark(); })
        .observe(lists(), { subtree: true, childList: true, attributes: true, attributeOldValue: true, attributeFilter: ["class", "data-upnext", "data-uprank", "data-past"] });
      queueMicrotask(mark);  // once the page's own setup is done: `mates()` reads what it declares after this
    }
    return { applyFolds, toggleFold };
  };

  // ---- One read for a burst of moves (§4.5 *Responsiveness* rule 4 *One read answers a burst of moves*, TD-3364) ----
  // The Queue's and a card's page's reads go through one gate. `send(ask)` makes the read and settles once its answer is
  // drawn; `blocked()` is true while a card is dragged. An ask is `{whole, anchor}`, how its read is drawn and the card a
  // back-forward return is anchored on: the read's own, so one that is out takes nothing from a later ask. Asks joined
  // into one read are whole where any was, on the last anchor given. `ask` answers with a promise of its read's end.
  // **Unasked reads are spaced** (TD-3482): a move's (`moved`) and a poll's (`poll`) is sent no sooner than `least`
  // after the gate is made and after the end of the last read of any kind, save a move inside the page's own press.
  AO.readGate = function ({ send, blocked, wait = 1500, least = 5000 }) {
    let out = null, next = null, timer = null, due = 0;
    let free = Date.now() + least;  // no unasked read before this
    let owed = false;  // an unasked read a read that is out has yet to be followed by
    const make = () => { const a = { whole: false, anchor: null, back: false }; a.done = new Promise((res) => { a.end = res; }); return a; };
    const join = (a, o) => { a.whole = a.whole || !!o.whole; if (o.anchor) a.anchor = o.anchor; if (o.returned) a.back = true; return a.done; };
    const drop = () => { if (timer !== null) clearTimeout(timer); timer = null; owed = false; };  // the waiting unasked read
    function go() {
      if (out || !next || (blocked && blocked())) return;
      const a = out = next; next = null;
      let p;
      try { p = Promise.resolve(send(a)); } catch (err) { p = Promise.reject(err); }
      p.catch(() => {}).then(() => {
        out = null; free = Date.now() + least; a.end();
        const after = owed; owed = false;
        go();
        if (after && !out && !next) unasked(false);
      });
    }
    // read at once, or once when the read that is out, or the drag, ends; an unasked read waiting joins it. A page
    // returned to tells it twice (`returned`: it is visible, it is shown): the second joins the first's read where that
    // is out or waiting
    function ask(o) {
      o = o || {};
      const back = o.returned && [next, out].find((a) => a && a.back);
      if (back) return join(back, o);
      drop();
      next = next || make();
      const done = join(next, o);
      go();
      return done;
    }
    // a read nobody asked for: the first starts the wait, the rest join it, as they join one not yet sent. `press`: a
    // move inside the page's own press waits `wait` alone, and is sent at the end of a read that is out
    function unasked(press) {
      if (next) return;
      if (out) { if (press) ask(); else owed = true; return; }  // that read may have been answered before the move
      const now = Date.now(), at = press ? now + wait : Math.max(now + wait, free);
      if (timer !== null) { if (due <= at) return; clearTimeout(timer); }
      due = at;
      timer = setTimeout(() => { timer = null; ask(); }, at - now);
    }
    return {
      ask,
      moved() { unasked(AO.pressNear()); },  // a `rows` or a `counts` move
      poll() { unasked(false); },
      // a hold that begins makes every whole read already asked a patch and lets its anchor go; a later ask is its own
      held() { [out, next].forEach((a) => { if (a) { a.whole = false; a.anchor = null; } }); },
      hidden() { [out, next].forEach((a) => { if (a) a.back = false; }); },  // the next return is another
      go,  // the drag ended
    };
  };

  // ---- A card's page (design §4.5 screen 12 *The card's page*, §4.5a *Card page*; TD-1558, built by TD-1762) ----
  // One card, drawn by the Queue's card renderer, that holds still as the Queue does with the card as the page: a
  // re-read (`/card/<id>?part=1`) patches values in place and marks *gone*; an item or row arriving and the card's
  // own group changing wait, counted in the bar; Refresh draws the reading whole. The hold is an item's or a row's
  // (a mouse pointer over it, keyboard focus in it, its menu open); an open box holds the whole page. The page never
  // follows a card that changes id: where the reading holds no card with its id, every item and row is *gone* but
  // one the person's own press answered, and the bar reads *done* or *no longer on the Queue* alone.
  const CARD_FROM = "qcardfrom";  // the tab's entry the Queue writes before it opens a card's page (TD-1763)
  const CARD_OPEN_GROUPS = { in_progress: "In progress", waiting: "Waiting", up_next: "Up next" };
  // the parts of the card a patch draws again where they differ (its items and rows are patched unit by unit)
  const CARD_PARTS = [".qhead .qmain > .qid", ".qhead .qtitle", ".qhead .qpword", ".qhead .qsaid", ".qhead .qtally",
    ".qhead .qright", ".qcard > .qblock", ".qbody > .qunder", ".qbody > .qnotices", ".qcard > .qtrack", ".qleftn"];
  // the bar's words for a card's page, in the design's order; `d` from `AO.cardDiff`
  AO.cardBarParts = (d) => {
    const s = (n) => (n === 1 ? "" : "s"), parts = [];
    if (d.left) return [d.topDone ? "done" : "no longer on the Queue"];
    if (d.items) parts.push({ t: `${d.items} new item${s(d.items)}`, ask: d.asks > 0 });
    if (d.moved) parts.push(`moved to ${d.moved}`);
    if (d.done) parts.push("done");
    if (d.changed) parts.push(`${d.changed} changed`);
    return parts.map((p) => (typeof p === "string" ? { t: p, ask: false } : p)).map((p) => (p.ask ? p : p.t));
  };
  // a card page's address (`?row=…&item=…`, §4.5 screen 12 *Addresses*): the item it names and its row, found in
  // `lists` (a mail item by its message id, else an element by the id or its short id, else a header or row by its id)
  AO.cardAddress = function (lists, search, byId) {
    const p = new URLSearchParams(search), row = p.get("row"), item = p.get("item");
    const find = (x) => x && ($(`.mailrow[data-msg="${CSS.escape(x)}"]`, lists) || byId(x) || byId(x.replace(/^.*#/, ""))
      || $(`.qhead[data-qid="${CSS.escape(x)}"], .qrow[data-qid="${CSS.escape(x)}"]`, lists));
    return { it: find(item), at: find(row) };
  };
  // the address rings its item, else its row, the one ring on `page`; run again after each draw of a re-read, since a
  // patch or a whole draw replaces the node the ring was on (TD-1791)
  AO.ringAddress = function (page, lists, search, byId) {
    const a = AO.cardAddress(lists, search, byId), el = a.it || a.at;
    // a row in a closed fold is opened to (the page's *n done*, TD-3495), but a fold the person shut stays shut
    for (let d = el && el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) {
      if (!(AO.shutFold && d.dataset && AO.shutFold(d.dataset.fold))) d.open = true;
    }
    if (el && !el.classList.contains("qring")) {
      $$(".qring", page).forEach((x) => x.classList.remove("qring"));
      el.classList.add("qring");
    }
    return a;
  };
  // the difference between the drawn card and the reading's (both `AO.qModel` copies of one card): `left` where the
  // reading holds no card with the page's id; `items` the items not drawn in the block the reading holds them in
  // (`asks` those in Decide or Do), each counted once there; `moved` the open group it moved to; `done` the card
  // completing or its top entry among the completed ids; `changed` the *gone* or *done* units, a row arriving, an
  // order change inside a block; `gone` and `doneUnits` the drawn units to mark
  AO.cardDiff = function (drawn, reading, id, found, topDone, own, ownLive) {
    own = own || (() => false); ownLive = ownLive || own;  // as `AO.qDiff`'s two
    const d = drawn.cards.get(id) || [...drawn.cards.values()][0], r = found ? reading.cards.get(id) : null;
    const out = { left: !r, topDone: !!topDone, items: 0, asks: 0, moved: "", done: false, changed: 0, gone: [], doneUnits: [] };
    if (!d) return out;
    if (!r) {
      Object.values(d.units).forEach((ks) => ks.forEach((k) => { if (!own(k)) out.gone.push(k); }));
      return out;
    }
    const rDone = r.done || new Set(), dDone = d.done || new Set();
    const drawnAll = new Set(Object.values(d.units).flat());
    Object.entries(r.units).forEach(([b, ks]) => ks.forEach((k) => {
      if (!k.startsWith("m:") || ownLive(k) || (d.units[b] || []).includes(k)) return;
      out.items++; if (Q_BLOCKS.includes(b)) out.asks++;
    }));
    const newItem = (k) => k.startsWith("m:") && Object.entries(r.units).some(([b, ks]) => ks.includes(k) && !(d.units[b] || []).includes(k));
    Object.entries(d.units).forEach(([b, ks]) => ks.forEach((k) => {
      if (rDone.has(k) && !dDone.has(k)) { out.doneUnits.push(k); out.changed++; return; }
      if (!(r.units[b] || []).includes(k)) {
        if (own(k)) return;
        out.gone.push(k);
        if (!newItem(k)) out.changed++;  // an item that moved block counts once, in *n new items*
      }
    }));
    Object.entries(r.units).forEach(([b, ks]) => {
      const mine = d.units[b] || [];
      ks.forEach((k) => { if (k.startsWith("r:") && !drawnAll.has(k)) out.changed++; });  // a row arriving
      const common = ks.filter((k) => mine.includes(k)), was = mine.filter((k) => ks.includes(k));
      if (common.join(" ") !== was.join(" ")) out.changed++;  // a place change inside the card
    });
    if (r.headDone && !d.headDone) out.changed++;
    if (r.group !== d.group && CARD_OPEN_GROUPS[r.group]) out.moved = CARD_OPEN_GROUPS[r.group];
    out.done = (r.group === "completed" && d.group !== "completed") || !!topDone;
    out.same = r.group === d.group && !out.items && !out.changed && Object.keys(d.units).length === Object.keys(r.units).length;
    return out;
  };
  // ---- the Queue's *Matches* line opens the match (§4.5 screen 12 *The line opens the match*, TD-3761) ----
  // where each place `ui/cardfind.py` names is drawn on a card's page
  const FIND_PLACES = {
    asked: ".qbody .qmail .mhead, .qbody .qmail .mfoot",
    others: ".qbody .qmail .alead",
    synopsis: ".qaboutp .qsyn, .qaboutp .qsynpr",
    context: ".qaboutp .qpctx, .qbody .qmail details.fold",
    full: "details.infull",
    notes: ".qnotesp",
    done: ".qdline",
  };
  const placeOf = (root, place) => {
    if (place.startsWith("entry:")) {
      const id = place.slice("entry:".length);
      return $$(".qrow[data-qid]", root).filter((r) => ((r.querySelector(".qid") || {}).textContent || "").trim() === id);
    }
    return Object.prototype.hasOwnProperty.call(FIND_PLACES, place) ? $$(FIND_PLACES[place], root) : [];
  };
  // the typed words as one pattern: an id is not marked inside a longer number, and a qualified one is found where
  // the page bares it
  const findPattern = (find) => {
    const forms = [];
    AO.findWords(find).forEach((w) => {
      const isId = AO.entryIds().isFindRef(AO.qWord(w)), own = [w];
      if (isId && w.indexOf("#") > 0) own.push(w.slice(w.indexOf("#")));
      own.forEach((f) => forms.push({ f, end: isId ? "(?![0-9])" : "" }));
    });
    forms.sort((a, b) => b.f.length - a.f.length);
    const source = forms.map((x) => x.f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + x.end).join("|");
    return source ? new RegExp(source, "gi") : null;
  };
  // Opens the fold holding the first match in `place` (else the page's first), scrolls to it and highlights the typed
  // words through `CSS.highlights`, which changes nothing in the page; a browser without it opens and scrolls alone.
  // `showRest(panel, on)` shows a synopsis past its first section.
  AO.findMark = function (root, find, place, showRest) {
    const re = findPattern(find);
    if (!re) return;
    // every fold and synopsis open while looking: what the sheet still hides then is not drawn
    const shut = $$("details:not([open])", root).filter((d) => !d.matches(".more, .qdots"));
    const cut = $$(".qaboutp:not(.open)", root);
    shut.forEach((d) => { d.open = true; });
    cut.forEach((p) => showRest(p, true));
    const hits = [];
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
      const n = walk.currentNode, el = n.parentElement;
      if (!el || el.closest(".menu, dialog, script, style") || !el.getClientRects().length) continue;
      for (const m of n.nodeValue.matchAll(re)) hits.push({ node: n, at: m.index, end: m.index + m[0].length });
    }
    const scope = placeOf(root, place || "");
    const first = hits.find((h) => scope.some((x) => x.contains(h.node))) || hits[0];
    shut.forEach((d) => {
      if (!(first && d.contains(first.node))) { d.open = false; return; }
      d.setAttribute("data-findopen", "");
      if (d.dataset.fold) AO.holdFoldOpen(d.dataset.fold);
    });
    const rest = first && first.node.parentElement.closest(".qsynrest");
    cut.forEach((p) => {
      if (rest && p.contains(rest)) p.setAttribute("data-findopen", "");
      else showRest(p, false);
    });
    if (!first) return;
    const rangeOf = (h) => {
      const r = document.createRange();
      r.setStart(h.node, h.at);
      r.setEnd(h.node, h.end);
      return r;
    };
    // the element into view first, which moves a box that scrolls inside itself; then the window by the match's own
    // rectangle: a paragraph taller than the window, centred, leaves a match near either end off the screen
    first.node.parentElement.scrollIntoView({ block: "center", behavior: "instant" });
    const at = rangeOf(first).getBoundingClientRect();
    window.scrollBy({ top: at.top + at.height / 2 - window.innerHeight / 2, behavior: "instant" });
    if (typeof CSS === "undefined" || !CSS.highlights || typeof Highlight !== "function") return;
    // every match, those in a fold or a section still shut among them: the person may open it
    const ranges = hits.map(rangeOf);
    CSS.highlights.set("cardfind", new Highlight(...ranges));
  };

  AO.cardPage = function () {
    const page = $("#cardpage"); if (!page) return;
    const id = page.dataset.card, top = page.dataset.top || "";
    const lists = $("#cardlists", page), bar = $("#qbar", page), barWords = bar && $(".qbarw", bar), refreshBtn = bar && $("#qrefresh", bar);
    const parse = (html) => { const t = document.createElement("template"); t.innerHTML = html; const d = document.createElement("div"); d.appendChild(t.content); return d; };
    let reading = null, readingHtml = "", readAt = 0, left = false, opened = false;
    // the reading's validator (§4.5 *Responsiveness* rule 4, TD-3481): set where `reading` is set and nowhere else;
    // `owes` while a press's keep has been live at a send and no body to a read sent with none live is taken yet
    let tag = "", owes = false;
    // the notes open, the *n done* fold as the person left it (§4.5 screen 12 *The ticket card's page*); a completed
    // line's body open; a synopsis the person opened past its first section stays open through a redraw
    const synOpen = new Set();
    // the address's find and place (a *Matches* line), marked on the first draw alone
    const asked = new URLSearchParams(location.search);
    let toMark = asked.get("find") || "";
    function markFind() {
      if (!toMark || !(drawnCard() || $(".qdline", lists))) return;
      AO.findMark(lists, toMark, asked.get("in"), (p, on) => {
        if (on) synOpen.add(p.dataset.about); else synOpen.delete(p.dataset.about);
        synShow(p, on);
      });
      toMark = "";
    }
    function synShow(panel, on) {
      panel.classList.toggle("open", on);
      const b = $(".qsynmore", panel);
      if (b) { b.setAttribute("aria-expanded", String(on)); b.textContent = on ? "Show less" : "Show the rest"; }
    }
    function openFolds(root) {
      // a fold the person shut stays shut: its own toggle is a re-read's cue, which would open it again (TD-3495)
      $$("details.qread", root).forEach((d) => { if (!AO.shutFold(d.dataset.fold)) d.open = true; });
      $$(".qdline .qdbody", root).forEach((b) => { b.hidden = false; });
      $$(".qaboutp", root).forEach((p) => { if (synOpen.has(p.dataset.about)) synShow(p, true); });
    }
    lists.addEventListener("click", (e) => {
      const b = e.target.closest ? e.target.closest(".qsynmore") : null;
      const panel = b && b.closest(".qaboutp");
      if (!panel) return;
      const on = !panel.classList.contains("open");
      if (on) synOpen.add(panel.dataset.about); else synOpen.delete(panel.dataset.about);
      synShow(panel, on);
    });
    // ‹ Queue: back in history when the Queue opened this page, else the Queue's find for the card
    const back = $("#cardback", page);
    if (back) back.addEventListener("click", (e) => {
      const from = sess.get(CARD_FROM);
      let ref = "";
      try { ref = new URL(document.referrer).pathname; } catch (err) { ref = ""; }
      if (from && from.card === id && ref === "/queue" && history.length > 1) { e.preventDefault(); history.back(); }
    });
    // an item's or a row's hold: the pointer over it, keyboard focus in it, its menu open; an open box holds the page
    const unitOf = (t) => (t && t.closest ? t.closest(Q_UNITS + ", .qhead[data-qid], .qaboutp") : null);
    let pointerOn = null;
    // a dialog, a card's own words box (*Something else…*) or a held answer: the page holds while any is there
    const boxOpen = () => !!document.querySelector(`dialog[open], #cardlists .qsay, #cardlists ${AO.qHeld}`);
    function held(u) {
      if (u.querySelector("details.more[open], details.qdots[open]")) return true;
      if (document.hidden) return false;
      if (pointerOn && (u === pointerOn || u.contains(pointerOn))) return true;
      const a = document.activeElement;
      return !!(a && u.contains(a) && a.matches && a.matches(":focus-visible"));
    }
    const drawnCard = () => $(".qgroup .qcard[data-card]", lists);
    const unitsOf = (c) => (c ? [...c.querySelectorAll(Q_UNITS)].filter((u) => u.closest(".qcard") === c) : []);
    const unitIn = (c, b, k) => unitsOf(c).find((u) => AO.qUnitKey(u) === k && AO.qBlockOf(u) === b) || null;
    let freed = false;  // a refused press: the values that waited are drawn with the refusal
    // a unit or header part replaced by the reading's, a reason typed in its *why?* kept (TD-1808)
    function swap(el, from) {
      const whys = AO.denyWhys(el), n = from.cloneNode(true);
      el.replaceWith(n); AO.restoreDenyWhys(n, whys);
    }
    const groupOf = (x) => (x.closest(".qgroup") || { dataset: {} }).dataset.group;
    function patch() {
      if (!reading) return;
      const found = $("#cardfound", reading), c = drawnCard();
      AO.answersRead(reading, !!(found && found.dataset.found));
      // a box open while the card has left the Queue keeps its words, its send disabled (§4.5 screen 12)
      boxLeft(!!c && !(found && found.dataset.found) && boxOpen());
      if (boxOpen() && !freed) return;  // an open box holds the whole page, values too
      const isFound = !!(found && found.dataset.found);
      const rc = isFound ? $(".qgroup .qcard[data-card]", reading) : null;
      const rid = rc ? rc.dataset.card : id;
      const diff = AO.cardDiff(AO.qModel(lists), AO.qModel(reading), c ? c.dataset.card : rid, isFound && !!rc && (!c || rc.dataset.card === c.dataset.card),
        found && found.dataset.topdone, AO.qOwn, AO.qOwnLive);
      left = diff.left && !!c;
      // a unit another card draws now: *gone — now on <card> ›*, a link to that card's page
      let now = {};
      try { now = JSON.parse((found && found.dataset.now) || "{}"); } catch (err) { now = {}; }
      const goneOn = (u, k, word) => {
        const to = now[k];
        if (!to) { AO.qGone(u, true, word); return; }
        AO.qGone(u, true, `gone — now on ${to.replace(/^.*#/, "")} ›`, `/card/${encodeURIComponent(to)}`);
      };
      // a page drawn as a completed line whose card reopened (or a card drawn now as a line): one change, for Refresh
      if (!c) { drawBar(isFound && !!rc ? { left: false, items: 0, asks: 0, moved: "", done: false, changed: 1 } : null); return; }
      const here = !!(c && rc && !diff.left);
      if (here) {
        // a press was drawn on it (`AO.qPressDrawn`): this patch is what gives it its answers back, and
        // `AO.remarkPresses` puts the mark back where a press is still kept
        delete c.dataset.pressdrawn;
        cardLinks(reading);  // the drawn side has had it
        const errs = AO.rowErrs(lists);
        let swapped = false;
        // values in place: a unit the person is not on, from the reading's same unit; the header's words
        const gone = new Set(diff.gone), done = new Set(diff.doneUnits);
        unitsOf(c).filter((u) => !u.querySelector(Q_UNITS)).forEach((u) => {
          const k = AO.qUnitKey(u), b = AO.qBlockOf(u), ru = unitIn(rc, b, k);
          if (ru && !ru.querySelector(Q_UNITS) && !(held(u) && !freed) && !AO.sameDrawn(u, ru)) { swap(u, ru); swapped = true; }
        });
        CARD_PARTS.forEach((sel) => {
          const a = $(sel, c), b = $(sel, rc), head = a && a.closest(".qhead");
          if (a && b && !(head && held(head) && !freed) && !AO.sameDrawn(a, b)) { swap(a, b); swapped = true; }
        });
        // the panels *About the question*, each by its item, held as a row is. One whose item the reading no longer
        // holds stays where it is until **Refresh**, as the item does: nothing here moves. Its words are a value; its
        // heading is chosen when the card is drawn whole
        $$(".qaboutp", c).forEach((p) => {
          const a = $(".qpbox", p), b = $(`.qaboutp[data-about="${CSS.escape(p.dataset.about)}"] .qpbox`, rc);
          if (a && b && !(held(p) && !freed) && !AO.sameDrawn(a, b)) { swap(a, b); swapped = true; }
        });
        // the card element itself is not swapped: its look, and over what was, the presses still kept (TD-3364)
        if (groupOf(c) === groupOf(rc)) AO.qLook(c, rc);
        if (swapped) { AO.restoreRowErrs(c, errs); AO.remarkPresses(c); AO.reopenFolds(c); }
        AO.qTktMenus(c);
        unitsOf(c).forEach((u) => {
          const k = AO.qUnitKey(u);
          if (gone.has(k) && !done.has(k)) goneOn(u, k, ""); else AO.qGone(u, done.has(k), done.has(k) ? "done" : "");
        });
        // a reading that holds the id again withdraws the header's *gone*; its top archived draws *done*
        const head = [...c.children].find((x) => x.classList.contains("qhead")), rh = [...rc.children].find((x) => x.classList.contains("qhead"));
        if (head) AO.qHeadDone(head, !!(rh && rh.getAttribute("data-done") !== null));
        // the place patches as a value while the group holds
        if (!diff.moved && !diff.done) { const w = $("#cardwhere", page), rw = $("#cardwhereread", reading); if (w && rw) w.innerHTML = rw.innerHTML; }
      } else if (c && diff.left) {
        // the id left: every item and row *gone* at once, its controls hidden, but one the person's own press answered
        const gone = new Set(diff.gone);
        unitsOf(c).forEach((u) => { const k = AO.qUnitKey(u); if (gone.has(k)) goneOn(u, k, "gone"); else AO.qGone(u, false); });
        const head = [...c.children].find((x) => x.classList.contains("qhead"));
        if (head) AO.qHeadDone(head, true, "gone");
      }
      AO.qcardReapply(lists, reading, new Map(here ? [[c, "units"]] : []));
      openFolds(lists);
      cardLinks();
      ringAddress();  // a replaced item takes the ring with it (TD-1791)
      drawBar(diff);
    }
    // a box still open over a card that has left the Queue: its words kept, its send disabled, *the card has left
    // the Queue*; withdrawn when a reading holds the card again or the box closes
    function boxLeft(on) {
      // a dialog, or a card's own words box (*Something else…*), which is open while it is drawn
      $$("dialog, #cardlists .qsay", document).forEach((dlg) => {
        const here = on && (dlg.open || dlg.classList.contains("qsay"));
        $$("button.primary", dlg).forEach((b) => {
          if (here && !b.disabled) { b.disabled = true; b.dataset.cardleft = "1"; }
          if (!here && b.dataset.cardleft) { b.disabled = false; delete b.dataset.cardleft; }
        });
        let w = $(".cardleftw", dlg);
        if (here && !w) {
          w = document.createElement("div"); w.className = "meta warn cardleftw"; w.textContent = "the card has left the Queue";
          dlg.appendChild(w);
        }
        if (!here && w) w.remove();
      });
    }
    // a link the card renderer draws to another card is that card's page; one to a row of this card stays an anchor
    // (`root` a reading's copy, judged by the same drawn card, so the two compare alike)
    function cardLinks(root) {
      $$('a.qon[href^="#"], a.qsub[href^="#"], a.holdsref[href^="#"], .qbuilds a[href^="#"], .meta a[href^="#"]', root || lists).forEach((a) => {
        let q = "";
        try { q = decodeURIComponent(a.getAttribute("href").slice(1)); } catch (err) { return; }
        if (!AO.entryIds().endsInId(q)) return;
        const here = document.getElementById(q) || $(`[data-qid="${CSS.escape(q)}"]`, lists)
          || (!q.includes("#") && $$("[data-qid]", lists).some((x) => x.dataset.qid.replace(/^.*#/, "") === q));
        if (!here) a.setAttribute("href", `/card/${encodeURIComponent(q)}?row=${encodeURIComponent(q)}`);
      });
    }
    function drawBar(diff) {
      if (!bar) return;
      const parts = diff ? AO.cardBarParts(diff) : [];
      bar.classList.remove("notlive");
      $(".qbarlive", bar).textContent = "● live";
      barWords.innerHTML = "";
      if (!parts.length) barWords.textContent = "· up to date";
      parts.forEach((p) => {
        const sp = document.createElement("span");
        sp.textContent = "· " + (typeof p === "string" ? p : p.t) + " ";
        if (typeof p !== "string") sp.className = "qbarask";
        barWords.appendChild(sp);
      });
      refreshBtn.hidden = !parts.length;
      refreshBtn.disabled = boxOpen();
      AO.qbarFloat(bar, !!parts.length);
    }
    function notLive(why) {
      if (!bar) return;
      bar.classList.add("notlive");
      AO.qbarFloat(bar, false);
      $(".qbarlive", bar).textContent = "not live";
      barWords.textContent = why || `— last read ${readAt ? AO.qAge(Date.now() - readAt) : "never"}`;
    }
    // Refresh, and a back-forward return: the reading drawn whole; where the id left, the Queue's find
    function drawWhole(back) {
      if (!reading) return;
      // where the reading holds no card with the id, Refresh opens the Queue's find; a back-forward return marks
      // the drawn card *gone* instead, never blanking it
      const f = $("#cardfound", reading), gone = !(f && f.dataset.found) && !!(drawnCard() || $(".qdline", lists));
      if (gone) { if (back) { patch(); return; } location.href = top ? `/queue#${encodeURIComponent(top)}` : "/queue"; return; }
      const menus = AO.openMenus(lists), errs = AO.rowErrs(lists), whys = AO.denyWhys(lists);
      lists.innerHTML = readingHtml;
      reading = parse(readingHtml);  // its links judged again by the card now drawn
      AO.qcardReapply(lists, reading); AO.restoreRowErrs(lists, errs); AO.remarkPresses(lists); AO.reopenFolds(lists); AO.reopenMenus(lists, menus);
      AO.restoreDenyWhys(lists, whys);
      openFolds(lists);
      cardLinks();
      ringAddress();
      const w = $("#cardwhere", page), rw = $("#cardwhereread", lists); if (w && rw) w.innerHTML = rw.innerHTML;
      drawBar(null);
      markFind();
    }
    if (refreshBtn) refreshBtn.addEventListener("click", () => {
      if (boxOpen()) return;  // Refresh cannot be pressed while a box is open
      $$("details.more[open], details.qdots[open]", lists).forEach((d) => { d.open = false; });
      drawWhole();
    });
    // the address's row and item: scroll to the row (the header for the top entry) and ring the item
    const byId = (x) => document.getElementById(x);
    const ringAddress = () => AO.ringAddress(page, lists, location.search, byId);
    function showAddress() {
      const { it, at } = ringAddress();
      if (at) at.scrollIntoView({ block: "center" });
      if (it) it.scrollIntoView({ block: "center" });
    }
    async function read(ask) {
      try {
        const q = AO.withPress(new URLSearchParams(location.search)); q.set("part", "1");
        // the units drawn, so the reading says which another card draws now (*gone — now on <card>*)
        unitsOf(drawnCard()).slice(0, 400).forEach((u) => q.append("u", AO.qUnitKey(u)));  // the server reads 400
        const live = AO.keepLive(); if (live) owes = true;
        const same = tag && reading && !owes && !$(".qcard[data-pressdrawn]", lists) ? tag : "";
        const res = await fetch(`${location.pathname}?${q}`, { cache: "no-store", headers: same ? { "If-None-Match": same } : {} });
        // the part the page holds (no body): nothing parsed or compared
        if (res.status === 304) {
          readAt = Date.now();
          if (ask.whole && !boxOpen()) drawWhole(true);
          else if (bar && bar.classList.contains("notlive")) patch();
          return;
        }
        const html = res.ok ? await res.text() : null;
        const fresh = html === null ? null : parse(html);
        // a failed or unserved read never replaces the reading (TD-1761's rule)
        if (!fresh || !$("#qcounts", fresh)) { notLive(opened ? "" : "· could not read the Queue — retrying"); if (!opened) setTimeout(() => gate.ask(), 5000); return; }
        const found = $("#cardfound", fresh);
        // opening (§4.5 screen 12 *Opening a card's page*): at load only, where the view holds no card with the id
        if (!opened) {
          opened = true;
          if (found && !found.dataset.found && !drawnCard() && !$(".qdline", lists)) { if (found.dataset.goto) { location.replace(found.dataset.goto); return; } }
        }
        reading = fresh; readingHtml = html; readAt = Date.now();
        tag = res.headers.get("ETag") || ""; if (!live) owes = false;
        if (ask.whole && !boxOpen()) drawWhole(true); else patch();
      } catch (err) { notLive(); }
    }
    const gate = AO.readGate({ send: read });  // one read for a burst of moves (TD-3364)
    // a hold ending draws what waited
    const release = () => setTimeout(() => { if (reading && !boxOpen()) patch(); }, 0);
    document.addEventListener("pointerover", (e) => { if (e.pointerType !== "mouse") return; const u = unitOf(e.target); if (u !== pointerOn) { pointerOn = u; if (u) gate.held(); release(); } });
    // a hold that begins: the pointer, a touch, keyboard focus, a menu or a box, on an item, a row or the header
    document.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse" && lists.contains(e.target) && unitOf(e.target)) gate.held(); });
    lists.addEventListener("focusin", (e) => { if (unitOf(e.target) && e.target.matches(":focus-visible")) gate.held(); });
    lists.addEventListener("click", (e) => {
      if (unitOf(e.target) && e.target.closest("button")) setTimeout(() => { if (boxOpen()) gate.held(); }, 0);
    }, true);
    document.addEventListener("pointerout", (e) => { if (e.pointerType === "mouse" && !e.relatedTarget && pointerOn) { pointerOn = null; release(); } });
    lists.addEventListener("focusout", release);
    lists.addEventListener("toggle", (e) => {
      if (!e.target.open) release(); else if (e.target.matches("details.more, details.qdots")) gate.held();
    }, true);
    document.addEventListener("close", () => { boxLeft(false); release(); }, true);
    document.addEventListener("ao:holdbegin", () => gate.held());
    document.addEventListener("ao:holdend", release);
    // a refused press (a 409): the box and its words kept, the values that waited drawn so the person sees why
    document.addEventListener("ao:refused", () => { freed = true; try { patch(); } finally { freed = false; } });
    // a back-forward return re-reads and draws whole, the open-box hold excepted: one read, which the return's two
    // events share; a page loaded again by Back or Forward asks its boot read whole, below
    window.addEventListener("pageshow", (e) => { if (e.persisted) gate.ask({ whole: true, returned: true }); });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) gate.ask({ returned: true }); else { pointerOn = null; gate.hidden(); release(); }
    });
    // a mail item's sentence opens its message page, Back to this page; j / k step this card's items
    page.addEventListener("click", (e) => {
      const link = e.target.closest(".mailrow a.pagelink");
      const body = !link && e.target.closest(".mailrow[data-page] .body, .mailrow[data-page] > .subj");
      if (!link && !body) return;
      if (body && (e.target.closest("a, summary, button") || String(window.getSelection ? window.getSelection() : "").trim())) return;
      if (link && (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) return;
      e.preventDefault();
      AO.openEntry(e.target.closest(".mailrow").dataset.msg);
    });
    if (typeof AO.refreshInboxPage !== "function") AO.refreshInboxPage = () => gate.ask();
    AO.pollInboxPage = () => gate.poll();  // the top bar's tick: unasked (TD-3482)
    // the page as served is the first reading, but where it drew no card: its first client read opens the address
    if (drawnCard() || $(".qdline", lists)) { opened = true; readingHtml = lists.innerHTML; reading = parse(readingHtml); tag = lists.dataset.etag || ""; }
    openFolds(lists);
    cardLinks();
    showAddress();
    markFind();
    const nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
    gate.ask({ whole: !!nav && nav.type === "back_forward" });
    setInterval(() => { if (!streamsUp) gate.poll(); }, 30000);  // with a stream, its `rows` re-reads (TD-3217)
    // the kept rows moved (§4.4 *The rows a page draws*, TD-3192): read again once, after the build, never on an
    // event alone — a `queue` event is a build first, and its `rows` follows
    let rowsRev = null;
    connectEvents((ev) => {
      if (ev.event !== "rows") return;
      if (rowsRev !== null && ev.rev !== rowsRev) gate.moved();
      rowsRev = ev.rev;
    }, "light=1");  // the light stream: this page reads `rows`, `counts`, `usage` and `op` alone (TD-3329)
    let rev = null;
    document.addEventListener("ao:counts", (e) => {
      const r = e.detail && e.detail.rev;
      if (rev !== null && r !== rev) gate.moved();
      rev = r === undefined ? rev : r;
    });
  };

  // The Queue's picks, read in the browser as `ui.queue` reads them on the server (§4.5 screen 12 *Filters*,
  // §4.5a *Queue page: filters, find*; TD-829): `qPicks` is `queue_picks`, `qQuery` `picks_query`, `qWord` and
  // `qFinds` `_find_word` and `_finds`, `qRefs` the home's `refs`, and `qPass` the test `apply_picks` makes of a
  // card, a completed line or an *other work* line. A press answers with these and no request.
  const Q_FILTERS = ["needs-you"];
  AO.qRefs = (text) => {
    return AO.entryIds().refs(text);
  };
  // whether a completed line's entry ids (`data-ids`, space-separated) name the id a `/queue#<id>` address asks for:
  // the same ref, zero-padded as qRefs writes it, and a bare id any repo's (TD-1762). Pure, for a test.
  AO.qIdsHave = (ids, id) => {
    const want = AO.qRefs(id)[0];
    if (!want) return String(ids || "").split(" ").includes(id);
    return AO.qRefs(String(ids || "")).some((r) => r === want || (!want.includes("#") && r.replace(/^.*#/, "") === want));
  };
  AO.qWord = (w) => {
    const ids = AO.entryIds();
    w = ids.upper(w);
    const refs = ids.isRef(w) ? AO.qRefs(w) : [];
    return (refs[0] || w).toLowerCase();
  };
  AO.qFinds = (w, text) => {
    if (AO.entryIds().isFindRef(w)) return String(text).split(/\s+/).some((t) => t === w || t.endsWith("#" + w));
    return String(text).includes(w);
  };
  AO.qPicks = (search) => {
    const p = new URLSearchParams(search || "");
    const many = (k) => {
      const out = [];
      p.getAll(k).forEach((v) => String(v).split(",").forEach((w) => { w = w.trim(); if (w && !out.includes(w)) out.push(w); }));
      return out;
    };
    const last = (k) => p.getAll(k).pop() || "";  // a repeated key reads as the server's does: the last
    const f = last("filter");
    // the old `repo` and `kind` picks and `filter=steering` read as not picked (TD-1287)
    return { filter: Q_FILTERS.includes(f) ? f : "", team: many("team"), find: last("find").split(/\s+/).filter(Boolean).join(" ") };
  };
  AO.qQuery = (picks, change) => {
    const p = { filter: picks.filter || "", team: [...(picks.team || [])], find: picks.find || "" };
    Object.entries(change || {}).forEach(([k, v]) => {
      if (k === "team" && Array.isArray(v)) p.team = [...v];  // a list replaces: `team: []` is **All**
      else if (k === "team") p.team = p.team.includes(v) ? p.team.filter((x) => x !== v) : [...p.team, v];
      else if (k === "filter") p.filter = p.filter === v ? "" : v;
      else p[k] = v;
    });
    const parts = p.filter ? [`filter=${p.filter}`] : [];
    // `team=@director` as the design writes it (TD-1935), `picks_query`'s `safe='@'`
    if (p.team.length) parts.push(`team=${encodeURIComponent(p.team.join(",")).replace(/%40/g, "@")}`);
    if (p.find) parts.push(`find=${encodeURIComponent(p.find)}`);
    return "/queue" + (parts.length ? "?" + parts.join("&") : "");
  };
  // Recently completed's windows nest (§4.5 *Page loads*: *only what is shown*, TD-882): the page holds the
  // lines of the window it was sent (`data-loaded`), so a narrower pick answers at once and a wider one is the
  // window to read — "" when nothing is to be read
  AO.Q_WINDOWS = ["4h", "day", "week", "month"];
  AO.qWinFetch = (loaded, want) => {
    const at = (w) => AO.Q_WINDOWS.indexOf(w);
    return at(want) > at(loaded || "day") ? want : "";
  };
  // a card's find text, built here from its rows' ids and titles rather than sent (§4.5 *Page loads*: *Nothing
  // the page does not read*, TD-892): `_find_text`'s rule — each id whole and bare, every word lower-cased.
  // `rows`: [{qid, title}], the card's header first; `qCardRows` reads them off a drawn card
  AO.qFindText = (rows) => {
    const bits = [];
    (rows || []).forEach((r) => {
      const q = String(r.qid || "");
      bits.push(q);
      AO.qRefs(q).forEach((ref) => bits.push(ref, ref.replace(/^.*#/, "")));
      bits.push(String(r.title || ""));
    });
    return bits.join(" ").toLowerCase();
  };
  AO.qCardRows = (card) => AO.qEntries(card) ? AO.qEntries(card).map((e) => ({ qid: e.q, title: e.t }))
    : $$(".qhead[data-qid], .qrows > .qrow[data-qid]", card).map((el) => ({ qid: el.dataset.qid, title: ($(".qtitle", el) || {}).textContent || "" }));
  // the summary line's bar (§4.5 screen 12 *The page's top section is one block*, TD-1293, TD-1311): a segment's
  // flex is its count, never under a sliver — the same one line as `ui.queue.bar_flex`, which draws it first
  AO.qBarFlex = (n, total) => Math.max(n, total * 0.012);
  AO.Q_SUMMARY_GROUPS = [["in_progress", "in progress", "--working"], ["waiting", "waiting", "--waiting"], ["up_next", "up next", "--ended"]];
  // the summary's words and the switch's hover, the twin of `ui.queue.summary_words` (TD-1311): `bar` the
  // segments `{n, word, needs}`, `summary` `{cards, needs, of}`; words, never markup, and no DOM
  AO.qSummaryWords = (bar, summary, filtered) => {
    const need = (n) => `${n} ${n === 1 ? "needs" : "need"} you`;
    const titles = bar.map((s) => `${s.n} ${s.word}` + (s.needs ? `, ${need(s.needs)}` : ""));
    const k = Number(summary.needs || 0), m = Number(summary.of || 0), shown = Number(summary.cards || 0);
    const entries = bar.map((s) => ({ n: s.n, word: s.word }));
    if (k && shown) entries.push({ n: k, word: k === 1 ? "needs you" : "need you" });  // none shown: no entry
    const cards = (entries.length ? "· " : "") + `${filtered ? `${shown} of ${m}` : m} card${m === 1 ? "" : "s"}`;
    const hover = `${k} card${k === 1 ? " needs" : "s need"} you — press to keep only these: it narrows the teams picked, it`
      + " picks none; the completed lines are hidden while it is on";
    return { titles, entries, cards, hover };
  };
  // the summary line and the switch's number and hover, recounted from the cards drawn (TD-1311): per group the
  // cards shown and those among them that need the person; `k` the cards the chips and the find pass that need
  // the person, whatever the switch is. With no `#qcounts` in the lists (the Queue not served) nothing is
  // recounted, so the hidden parts keep their last numbers; else it returns what it drew from
  // a group's stubs count as its cards (§4.5 screen 12 *Up next* and *Waiting*: *Only what is shown*, TD-3246,
  // TD-3330): `stubs` the drawn copy's, each with its `group`, `passStub(stub, picks)` whether the picks pass one
  AO.qDrawSummary = (top, lists, picks, filtered, pass, stubs, passStub) => {
    if (!$("#qcounts", lists)) return null;
    stubs = stubs || [];
    const bar = [];
    let shown = 0;
    AO.Q_SUMMARY_GROUPS.forEach(([key, word, color]) => {
      const g = $(`.qgroup[data-group="${key}"]`, lists);
      const on = [...(g ? $$(".qcard:not(.qoff)", g) : []).map((el) => el.dataset.status),
        ...stubs.filter((s) => (s.group || "up_next") === key && passStub(s, picks)).map((s) => s.status)];
      if (on.length) bar.push({ key, word, color, n: on.length, needs: on.filter((st) => st === "needs you").length });
      shown += on.length;
    });
    shown += $$(".qgroup .qcard.g-kept:not(.qoff)", lists).length;  // a kept card is shown, in no bar group (TD-1468)
    bar.forEach((s) => { s.flex = AO.qBarFlex(s.n, shown); });
    const all = $$(".qgroup .qcard", lists), any = { ...picks, filter: "" };
    const k = all.filter((el) => el.dataset.status === "needs you" && pass(el, any)).length
      + stubs.filter((s) => s.status === "needs you" && passStub(s, any)).length;
    const summary = { cards: shown, needs: k, of: all.length + stubs.length }, w = AO.qSummaryWords(bar, summary, filtered);
    const bel = $(".qsbar", top), leg = $(".qsleg", top);
    if (bel) {
      bel.hidden = !bar.length;
      bel.innerHTML = bar.map((s, i) => `<span class="qsbseg" style="flex: ${s.flex}" title="${w.titles[i]}">`
        + (s.n - s.needs ? `<i style="flex: ${s.n - s.needs}; background: var(${s.color})"></i>` : "")
        + (s.needs ? `<i class="qhatch" style="flex: ${s.needs}; --seg: var(${s.color})"></i>` : "") + "</span>").join("");
    }
    if (leg) {
      leg.innerHTML = w.entries.map((e, i) => (i < bar.length
        ? `<span><i style="background: var(${bar[i].color})"></i><b>${e.n}</b>${e.word}</span>`
        : `<span class="qsneeds"><i class="qhatch"></i><b>${e.n}</b>${e.word}</span>`)).join("")
        + `<span class="qscards">${w.cards}</span>`;
    }
    const sw = $("#qfneeds", top); if (sw) sw.title = w.hover;
    const n = $("#qfneedsn", top); if (n) n.textContent = String(k);
    return { bar, summary, words: w };
  };
  // whether a find is one the server is asked for (§4.5 screen 12 *When it is asked*, TD-3760): a word that is an id or
  // has three characters or more
  AO.qAskable = (find) => String(find || "").split(/\s+/).filter(Boolean)
    .some((w) => w.length >= 3 || AO.entryIds().isFindRef(AO.qWord(w)));
  // the *Matches* line's words and pieces for a `where` (§4.5 screen 12 *Why a card is there*), `[[piece, marked], …]`;
  // text, never markup
  AO.qWhere = (where, find) => {
    const words = String(find || "").split(/\s+/).filter(Boolean);
    const more = where.more ? ` and ${where.more} more place${where.more === 1 ? "" : "s"}` : "";
    return [[`Matches ${where.label}: `, false], ...AO.findSplit(where.text, words), [more, false]];
  };
  AO.qFiltered = (picks) => !!(picks.filter || picks.team.length || picks.find.split(/\s+/).filter(Boolean).length);
  // `item`: {kind: "card" | "line" | "other", status, repos, find}; `teams`: a team's name → its repo, and a
  // name no team holds is a repo — a repo chip's pick (TD-1287)
  // the Director chip (`@director`, §4.9b *The Director filter*, TD-1935) adds to the team chips: an item passes it
  // while it carries the director's open mail (`item.director`, a card's `data-director`)
  AO.qPass = (item, picks, teams) => {
    let repos = null;
    const byDirector = picks.team.includes("@director");
    if (picks.team.length) {
      const own = (t) => Object.prototype.hasOwnProperty.call(teams || {}, t);
      repos = new Set(picks.team.filter((t) => t !== "@director").map((t) => (own(t) ? teams[t] : t)).filter(Boolean));
      if (!repos.size) repos = new Set(["\0"]);
    }
    const words = picks.find.split(/\s+/).filter(Boolean).map(AO.qWord);
    const statusPick = !!picks.filter;
    if (item.kind === "other") return !(statusPick || !!repos || words.length > 0);
    const byRepoFind = !(repos && !(item.repos || []).some((r) => repos.has(r)) && !(byDirector && item.director)) && (item.hit || words.every((w) => AO.qFinds(w, item.find || "")));
    if (item.kind === "line") return !statusPick && byRepoFind;
    let ok = byRepoFind;
    if (picks.filter === "needs-you") ok = ok && item.status === "needs you";
    return ok;
  };

  // The Briefs page (design §4.5a *Briefs page*, TD-2055): + New brief, and each own brief's Save and Delete through
  // `brief_save`; a refusal is the host agent's words, in place. A save draws its result in place (§4.5
  // *Responsiveness*, rule 3, TD-3222): what it wrote is the brief's own fields, drawn as the read says (a new brief in
  // the list, a deleted one gone, + New brief's form empty and shut again); every other brief keeps what is typed in it
  // and the version it was typed against, a brief left open stays open, the one saved too, and + New brief's form left
  // open stays open unless the save was its own. Each brief's fold has an id of its name (`brief-<name>`), so
  // its fields are found again by name, not by place, when a brief is added or taken away above them.
  AO.briefs = function () {
    const page = $("#briefspage"); if (!page) return;
    const said = $("#briefssaid", page);
    const say = (t) => { const s = AO.liveOf(said); if (s) { s.textContent = t; s.hidden = false; } };
    const save = (body) => AO.timePress("brief_save", async (clock) => {
      const r = await clock.fetch("/api/briefs/save", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} say(t); return false; }
      return true;
    });
    // a brief changed from how it is drawn: its typing is what the redraw keeps
    const changed = (g) => $$("input, textarea", g).some((x) => x.value !== x.defaultValue)
      || $$("select", g).some((x) => [...x.options].some((o) => o.selected !== o.defaultSelected));
    const drawn = async (f, since) => {
      const s = AO.liveOf(said); if (s) s.hidden = true;
      const fold = f.closest("details[data-brief]"), name = fold && fold.open ? fold.dataset.brief : null;
      // every other brief's version before the read, so one typed in before the read or while it is out keeps the
      // version it was typed against
      const typedOn = new Map($$("details[data-brief] form.briefform", page).filter((g) => g !== f)
        .map((g) => [g.closest("details[data-brief]").dataset.brief, g.dataset.version]));
      const was = $("#briefblank", page), blankOpen = !!was && !was.hidden && !was.contains(f);
      if (!(await AO.drawAgain(f, $$("input, select, textarea", f), since))) { say(AGAIN); return; }
      // the fold holds what the save wrote, so it is drawn as read: the brief saved stays open as it was
      const now = name && document.getElementById(`brief-${name}`);
      if (now) now.open = true;
      // a brief whose typing is kept keeps the version it was typed against: the read's newer one would let its Save
      // or Delete overwrite what another writer saved since, which the host agent refuses at the older one
      typedOn.forEach((v, n) => {
        const g = $("form.briefform", document.getElementById(`brief-${n}`) || document.createElement("div"));
        if (g && changed(g)) { if (v === undefined) delete g.dataset.version; else g.dataset.version = v; }
      });
      // + New brief's form left open stays open, its draft in it, unless this save was its own
      const blank = $("#briefblank");
      if (blankOpen && blank) blank.hidden = false;
    };
    const add = $("#briefnew", page), blank = $("#briefblank", page);
    if (add && blank) add.addEventListener("click", () => { blank.hidden = false; $("[name=name]", blank).focus(); });
    $$("form.briefform", page).forEach((f) => {
      f.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const since = performance.now();
        const body = { name: f.elements.name.value.trim(), kind: f.elements.kind.value, text: f.elements.text.value, version: f.dataset.version || null };
        if (await save(body)) await drawn(f, since);
      });
      const del = $("[data-brief-delete]", f);
      if (del) del.addEventListener("click", async () => {
        const since = performance.now();
        if (await save({ name: f.elements.name.value, version: f.dataset.version, delete: true })) await drawn(f, since);
      });
    });
  };

  // **No save loads the page again** (design §4.5 *Responsiveness*, rule 3, TD-3196): a save on the Settings, team,
  // Tools and built-in seats' pages draws its result in place. `AO.drawAgain(from, done, since)` reads the page's own URL
  // again, swaps its `.page[id]` region for the one the read draws and runs each init `AO.onDraw` registered on it, so
  // its presses are bound to the new region. `done` is what the save wrote (an element, or a list of them): it is drawn
  // as the read says. Everything else the person holds is kept: the scroll, the focus (and a field's selection), every
  // field as typed, a form or a fold left open, and a form whose rows were added or taken away, which is kept whole. A
  // field typed in after `since` (the save's start; the call's, if none) is kept even inside `done`. The swap fires none
  // of the old region's handlers (a focused field's `change` would save a half-typed value), and a value kept in the
  // focused field and not yet committed still fires `change` when the person leaves it. The newest read wins: one a
  // later save's read overtakes answers with that read, which draws both saves' fields as written. It answers the new
  // region, or null where the read failed, and draws nothing then: the caller says what was saved where the page
  // cannot show it.
  AO.drawInits = [];
  AO.teamRefused = new Map();  // a team's row values its last save had refused, by team (the settings' submit)
  AO.teamSaid = new Map();  // the home's words for that refusal, said again on the card each time it is drawn
  const DRAW_FIELDS = "input, select, textarea, form, details";
  const drawShapes = new WeakMap();  // each form's fields as drawn: rows added or taken away since make it the person's
  const drawShape = (f) => [...drawKeys(f, "input, select, textarea").values()].join("|");
  const drawMarkShapes = () => $$(".page[id] form").forEach((f) => { if (!drawShapes.has(f)) drawShapes.set(f, drawShape(f)); });
  AO.onDraw = (fn) => { if (!AO.drawInits.includes(fn)) AO.drawInits.push(fn); fn(); drawMarkShapes(); };
  // when the person last typed in or changed each field: a field typed in while a save's read is out is theirs
  const drawEdited = new WeakMap();
  ["input", "change"].forEach((t) => document.addEventListener(t, (e) => { if (e.isTrusted) drawEdited.set(e.target, performance.now()); }, true));
  const DRAW_KEYS = ["login", "account", "node", "team", "section", "key", "host", "tool", "repo", "seat", "set"];
  // a field's place, the same on the page as drawn and as read again: its id, else its name under its keyed ancestors
  const drawKey = (el, root) => {
    if (el.id) return `#${el.id}`;
    const at = [`${el.tagName}:${el.name || ""}:${el.type === "radio" || el.type === "checkbox" ? el.value : ""}`];
    for (let n = el.parentElement; n && n !== root; n = n.parentElement) {
      if (n.id) { at.push(`#${n.id}`); break; }
      const k = DRAW_KEYS.filter((a) => n.dataset && n.dataset[a] !== undefined).map((a) => `${a}=${n.dataset[a]}`).join(",");
      if (k) at.push(`[${k}]`);
    }
    return at.reverse().join(" ");
  };
  // every field's key in `root`, made unique by its place among those sharing it (a weights row has no key of its own,
  // a repo row's switches share theirs), so the nth such field on the page drawn is the nth on the page read
  const drawKeys = (root, sel) => {
    const seen = new Map(), keys = new Map();
    $$(sel, root).forEach((el) => { const k = drawKey(el, root), n = seen.get(k) || 0; seen.set(k, n + 1); keys.set(el, `${k}~${n}`); });
    return keys;
  };
  const drawByKey = (root) => new Map([...drawKeys(root, DRAW_FIELDS)].map(([el, k]) => [k, el]));
  // the option a select shows as drawn: the last marked `selected`, else, with none marked, the first (a list box, none)
  const drawPick = (x) => {
    const marked = [...x.options].map((o, i) => (o.defaultSelected ? i : -1)).filter((i) => i >= 0);
    return marked.length ? marked.at(-1) : x.size > 1 || !x.options.length ? -1 : 0;
  };
  // a field changed from how it is drawn: a select against what it shows as drawn, so one drawn with no option marked
  // `selected` (a login's billing or pin while unset) is changed only once another option is picked
  const drawChanged = (x) => (x.type === "checkbox" || x.type === "radio" ? x.checked !== x.defaultChecked
    : x.tagName === "SELECT" ? (x.multiple ? [...x.options].some((o) => o.selected !== o.defaultSelected) : x.selectedIndex !== drawPick(x))
      : !["hidden", "button", "submit", "file"].includes(x.type) && x.value !== x.defaultValue);
  const drawTexty = (x) => x.tagName === "TEXTAREA" || (x.tagName === "INPUT" && !["checkbox", "radio", "hidden", "button", "submit", "file"].includes(x.type));
  // an element of a region another save's swap took away, found again on the page as it stands (by its id, else its
  // place under the region): a press's answer that lands after that swap is said there, never in the detached copy.
  // Null where the page no longer draws it
  AO.liveOf = (el) => {
    if (!el || el.isConnected) return el || null;
    if (el.id) return document.getElementById(el.id);
    const pg = el.closest && el.closest(".page[id]"), now = pg && document.getElementById(pg.id);
    if (!now || now === pg) return null;
    const k = drawKeys(pg, el.tagName).get(el);
    for (const [x, v] of drawKeys(now, el.tagName)) if (v === k) return x;
    return null;
  };
  let redraws = 0, drawNewest = null;
  // what every save whose read is still out wrote, each with its start: a read overtaken by a later one leaves its
  // save's fields to the later swap, which draws them as written, never as the person's typing
  let drawPending = [];
  AO.drawAgain = (from, done, since) => {
    const at = since === undefined ? performance.now() : since;
    const was = (from && from.closest && from.closest(".page[id]")) || $(".page[id]");
    if (!was) return Promise.resolve(null);
    const id = was.id, mine = ++redraws;
    // a save that answers after another's swap wrote what is now drawn in that swap's region
    (done ? (Array.isArray(done) ? done : [done]) : []).map((d) => AO.liveOf(d)).filter((d) => d && d.contains).forEach((d) => drawPending.push({ d, at }));
    drawPending.push({ d: null, at });
    const run = (async () => {
      let fresh = null;
      try {
        const r = await fetch(location.pathname + location.search, { headers: { Accept: "text/html" } });
        if (r.ok) fresh = new DOMParser().parseFromString(await r.text(), "text/html").getElementById(id);
      } catch (e) { /* the caller says it */ }
      // overtaken: the later read answers for this save too, drawn or failed
      if (mine !== redraws) return drawNewest;
      const pending = drawPending; drawPending = [];
      return drawSwap(id, fresh, pending);
    })();
    drawNewest = run;
    return run;
  };
  const drawSwap = (id, fresh, pending) => {
    const old = document.getElementById(id);
    if (!fresh || !old) return null;
    const wrote = pending.filter((p) => p.d);
    const first = Math.min(...pending.map((p) => p.at));
    const inDone = (el) => wrote.some((p) => p.d.contains(el));
    const outside = (el) => !inDone(el) && !wrote.some((p) => el.contains(p.d));
    // typed in since its own save went out (a field no save wrote: since the first of them)
    const typedAfter = (x) => {
      const mine = wrote.filter((p) => p.d.contains(x)).map((p) => p.at);
      return (drawEdited.get(x) || -1) >= (mine.length ? Math.max(...mine) : first);
    };
    const oldKeys = drawKeys(old, DRAW_FIELDS);
    // a form outside the save whose rows were added or taken away is the person's: kept whole, its presses as bound
    const keep = $$("form", old).filter((f) => outside(f) && drawShapes.has(f) && drawShapes.get(f) !== drawShape(f));
    const kept = (el) => keep.some((f) => f.contains(el));
    const fresher = drawByKey(fresh);
    const active = old.contains(document.activeElement) ? document.activeElement : null;
    const focus = active ? { el: active, key: oldKeys.get(active), from: active.selectionStart, to: active.selectionEnd } : null;
    // what the person holds, read off the page as it stands now, not when the read went out
    const typed = $$("input, select, textarea", old).filter((x) => !kept(x) && ((!inDone(x) && drawChanged(x)) || typedAfter(x)))
      .map((x) => ({ el: x, key: oldKeys.get(x), tag: x.tagName, checked: x.checked, value: x.value, picked: x.tagName === "SELECT" ? [...x.options].filter((o) => o.selected).map((o) => o.value) : null }));
    const open = $$("form, details", old).filter((x) => outside(x) && !kept(x)).map((x) => ({ key: oldKeys.get(x), shown: x.tagName === "DETAILS" ? x.open : !x.hidden }));
    const y = window.scrollY;
    const neu = document.importNode(fresh, true);
    // the old region goes without a word: leaving its focused field, or taking it out, would fire its `change`, and a
    // team row's or a keep-back's handler would save what is half typed
    const hush = (e) => { if (e.target instanceof Node && (old.contains(e.target) || !e.target.isConnected)) e.stopImmediatePropagation(); };
    const HUSH = ["change", "input", "blur", "focusout"];
    HUSH.forEach((t) => window.addEventListener(t, hush, true));
    try { if (active) active.blur(); old.replaceWith(neu); } finally { HUSH.forEach((t) => window.removeEventListener(t, hush, true)); }
    AO.drawInits.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
    // after the inits, so the kept form keeps the presses it was bound with and none twice
    const live0 = drawByKey(neu);
    keep.forEach((f) => { const n = live0.get(oldKeys.get(f)); if (n) n.replaceWith(f); });
    $$("form", neu).forEach((f) => { if (!drawShapes.has(f)) drawShapes.set(f, drawShape(f)); });
    const live = drawByKey(neu);
    open.forEach((o) => { const x = live.get(o.key); if (!x || !fresher.has(o.key)) return; if (x.tagName === "DETAILS") x.open = o.shown; else if (o.shown) x.hidden = false; });
    const moved = new Map();  // each field drawn with what the person typed, and the field it was typed in
    typed.forEach((t) => {
      const x = live.get(t.key); if (!x || x.tagName !== t.tag) return;
      if (x.type === "checkbox" || x.type === "radio") x.checked = t.checked;
      else if (t.picked) [...x.options].forEach((o) => { o.selected = t.picked.includes(o.value); });
      else x.value = t.value;
      moved.set(t.el, x);
      x.dispatchEvent(new Event("input", { bubbles: true }));  // never `change`: a team's row saves on its change
    });
    if (focus) {
      const x = live.get(focus.key);
      if (x) {
        x.focus({ preventScroll: true });
        try { if (focus.from !== null && focus.from !== undefined) x.setSelectionRange(focus.from, focus.to); } catch (e) { /* not a text field */ }
        // a value kept here and never committed: its `change` was hushed with the old field, so leaving fires it
        if (drawTexty(x) && (moved.get(focus.el) === x || x === focus.el)) {
          let fired = false;
          const saw = () => { fired = true; };
          x.addEventListener("change", saw);
          x.addEventListener("blur", () => setTimeout(() => {
            x.removeEventListener("change", saw);
            if (!fired && x.isConnected && x.value !== x.defaultValue) x.dispatchEvent(new Event("change", { bubbles: true }));
          }), { once: true });
        }
      }
    }
    // what the page keeps outside its fields, put back on the region drawn: each *i* panel as this browser left it
    // (the server draws it closed), and the fade of a rail of chips
    if (AO.applyHelpMarks) AO.applyHelpMarks(neu);
    $$(".setrail, .setchips", neu).forEach((r) => AO.railFade(r));
    window.scrollTo(0, y);
    return neu;
  };

  // The Tools page (design §4.2b *The page*, §4.5 screen 14, TD-1973): **Check again** reads this host's tools again
  // and draws the page afresh; **Install** opens the tool's install shell (TD-1972) and goes to its Focus, where the
  // install line waits typed for the person's Enter. A refusal is the host agent's words, in place.
  // the cure after a *cannot run* (design §4.9d *A team that cannot run says why*, TD-2770) on a team's page and a
  // built-in set's: **Clear pin** writes the login's pin through its Settings' own road, at the version the page read;
  // **Sign in** opens its tools shell; **Check again** reads a node's tools; **Add** is the band's own add (`add`)
  // a page's own `post` is timed as a press named by its path (`/api/tools/check` → `tools_check`), its answer the
  // frame after the caller draws what it returned (§4.5 *Responsiveness*, TD-3191)
  AO.pressOfPath = (path) => String(path).replace(/^\/api\//, "").replace(/[^a-z0-9]+/gi, "_");
  // what a save says where the page could not be read again to show it (§4.5 *Responsiveness*, rule 3)
  const AGAIN = "Saved, but the page could not be read again to show it: reload to see it.";
  AO.cures = function (box, { say, add }) {
    // untimed where the page's clock is not loaded (a test that runs this part alone)
    const timed = AO.timePress ? (path, run) => AO.timePress(AO.pressOfPath(path), run) : (path, run) => run({ fetch: (u, i) => fetch(u, i) });
    const post = (path, body) => timed(path, async (clock) => {
      const r = await clock.fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      return r.json();
    });
    box.addEventListener("click", async (ev) => {
      const b = ev.target.closest("button[data-cure]"); if (!b || b.disabled) return;
      const what = b.dataset.cure, login = b.dataset.cureLogin;
      if (what === "add") return add(login);
      const at = b.dataset.cureHost ? { host: b.dataset.cureHost } : {};
      b.disabled = true;
      try {
        if (what === "shell") {
          const s = await post("/api/tools/login/shell", { login });
          location.href = "/focus/" + encodeURIComponent(s.id);
          return;
        }
        if (what === "pin") await post("/api/tools/login/settings", { login, version: b.dataset.cureVersion || null, changes: { pin: "" }, ...at });
        else await post("/api/tools/check", at);
        // a cure writes no field the page draws: every field there keeps what is typed (§4.5 *Responsiveness*, rule 3)
        if (!(await AO.drawAgain(box, null))) { say(AGAIN); b.disabled = false; }
      } catch (e) { say(e.message); b.disabled = false; }
    });
  };
  AO.tools = function () {
    const page = $("#toolspage"); if (!page) return;
    // a press in a node's part sends its `host` and is answered there (§4.2b *A node's logins*, TD-2768)
    const part = (el) => (el && el.closest("[data-node]")) || null;
    const at = (el) => (part(el) ? { host: part(el).dataset.node } : {});
    // said on the page as it stands: a refusal that lands after another save's swap is never written into the old one
    const say = (text, el) => {
      const now = document.getElementById("toolspage") || page, p = part(AO.liveOf(el) || el);
      const box = p && $$("[data-node]", now).find((n) => n.dataset.node === p.dataset.node);
      const said = (box && $(".toolssaid", box)) || $("#toolssaid", now);
      said.textContent = text; said.hidden = false; said.classList.add("warn");
    };
    const post = (path, body) => AO.timePress(AO.pressOfPath(path), async (clock) => {
      const r = await clock.fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      return r.json();
    });
    // *trust a reading for* in the head on a switched host (§4.5a *Tools page: trust a reading for*, TD-2903): the
    // Settings card's own write on Enter or on leaving the field, then the page draws afresh; its words under the head
    // while it has focus, and a refusal there, in red, until the field changes
    const maxAge = $("#toolsmaxage", page), maxSaid = $("#toolsmaxsaid", page);
    if (maxAge && maxSaid) {
      let refused = false;
      const words = () => {
        if (!refused) { maxSaid.textContent = maxSaid.dataset.hint; maxSaid.classList.toggle("refused", false); }
        maxSaid.hidden = !refused && document.activeElement !== maxAge;
      };
      const send = async () => {
        const v = maxAge.value.trim(); if (v === (maxAge.dataset.was || "")) return;
        maxAge.dataset.was = v;
        const since = performance.now();
        try { await post("/api/settings/max_age", { max_age: v }); if (!(await AO.drawAgain(maxAge, maxAge, since))) { maxSaid.textContent = AGAIN; maxSaid.hidden = false; } }
        catch (e) { refused = true; maxSaid.textContent = e.message; maxSaid.classList.add("refused"); maxSaid.hidden = false; }
      };
      maxAge.addEventListener("focus", words);
      maxAge.addEventListener("blur", () => { send(); words(); });
      maxAge.addEventListener("input", () => { refused = false; words(); });
      maxAge.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); send(); } });
    }
    $$("#toolscheck, .toolsnodecheck", page).forEach((check) => check.addEventListener("click", async () => {
      check.disabled = true; check.textContent = "Checking…";
      // a check writes no field: a node's part keeps every form typed in it, as the home's does
      try { await post("/api/tools/check", at(check)); if (await AO.drawAgain(check, null)) return; say(AGAIN, check); }
      catch (e) { say(e.message, check); }
      check.disabled = false; check.textContent = "Check again";
    }));
    $$(".toolinstall", page).forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      try { const s = await post("/api/tools/install", { tool: b.dataset.tool }); location.href = "/focus/" + encodeURIComponent(s.id); }
      catch (e) { say(e.message); b.disabled = false; }
    }));
    // a login's and an account's controls on a switched host (§4.5a *Tools page: a login*, *an account*; TD-1974):
    // each its `ao login` / `ao account` verb, sending back the version the page read; a write draws the page afresh,
    // a shell goes to its Focus, and a refusal is the host agent's words, in place. A prompt left empty clears.
    // `data-tool-act`, never `data-act`: the page-wide handler sends every `[data-act]` press as a session's action
    const act = async (b) => {
      const row = b.closest("[data-login], [data-account]"); if (!row) return;
      const what = b.dataset.toolAct, v = row.dataset.version || null, login = row.dataset.login;
      let path, body;
      if (!login) {  // ✎ on an account
        const label = prompt(`Label for ${row.dataset.account} (empty clears it)`, row.dataset.label || "");
        if (label === null) return;
        path = "/api/tools/account/label"; body = { key: row.dataset.account, label, version: v };
      } else if (what === "shell") {
        path = "/api/tools/login/shell"; body = { login };
      } else if (what === "label") {
        const label = prompt(`Label for ${login} (empty clears it)`, row.dataset.label || "");
        if (label === null) return;
        path = "/api/tools/login/label"; body = { login, label, version: v };
      } else if (what === "note") {
        const text = prompt(`Note on ${login}: one line, no secret, as the file is kept in git (empty clears it)`, row.dataset.note || "");
        if (text === null) return;
        path = "/api/tools/login/note"; body = { login, text, version: v };
      } else if (what === "account") {
        const account = prompt(`Which account is ${login} signed into? An account's key, or a new account's name`, "");
        if (!account) return;
        path = "/api/tools/login/account"; body = { login, account, version: v };
      } else if (what === "settings") {  // the login's Settings form, under its row (TD-1974)
        const f = $("form.toolsettings", row); if (f) { f.hidden = !f.hidden; if (!f.hidden) { const x = $("select, input", f); if (x) x.focus(); } }
        return;
      } else if (what === "forget") {
        // the ended sessions that read nothing once it is forgotten, from the row's count (§4.9e, TD-2288)
        const n = Number(row.dataset.ended) || 0;
        const ended = n === 1 ? " 1 ended session ran on this login: it reads nothing until its folder is added again."
          : n > 1 ? ` ${n} ended sessions ran on this login: they read nothing until its folder is added again.` : "";
        if (!confirm(`Forget ${login}? Its folder stays on disk, and adding that folder again takes back its name.${ended}`)) return;
        path = "/api/tools/login/forget"; body = { login, version: v };
      } else return;
      b.disabled = true;
      try {
        const got = await post(path, { ...body, ...at(b) });
        if (what === "shell" && got && got.id) location.href = "/focus/" + encodeURIComponent(got.id);
        // a label, a note, an account or a forget is asked in a prompt, no field of the row: its Settings form keeps
        // what is typed in it
        else if (!(await AO.drawAgain(b, null))) { say(AGAIN, b); b.disabled = false; }
      } catch (e) { say(e.message, b); b.disabled = false; }
    };
    $$(".toollogin [data-tool-act], .toolacct [data-tool-act]", page).forEach((b) => b.addEventListener("click", () => {
      const d = b.closest("details.more"); if (d) d.open = false;
      act(b);
    }));
    // a send whose reply opens a tools shell goes to its Focus; any other draws the page afresh
    const sent = async (path, body, b) => {
      b.disabled = true;
      try {
        const got = await post(path, { ...body, ...at(b) });
        if (got && got.shell && got.shell.id) {
          if (got.billing_error) alert(got.billing_error);  // the login was added and its shell opened: say, then go
          location.href = "/focus/" + encodeURIComponent(got.shell.id);
        }
        else {
          if (got && got.shell_error) alert(got.shell_error);
          if (!(await AO.drawAgain(b, b.closest("form")))) { say(AGAIN, b); b.disabled = false; }
        }
      } catch (e) { say(e.message, b); b.disabled = false; }
    };
    // an account's keep-back field (§4.2b *The gauge*, TD-1975): `ao gate`'s forms written to the home's settings.yml
    // through the Settings card's own write, on Enter or on leaving the field; Remove clears a reserve on a window
    // the reading no longer reports
    const keep = async (box, label, value, b, typed) => {
      if (b) b.disabled = true;
      const since = performance.now();
      try {
        await post("/api/settings/usage", { account: box.dataset.account, reserves: { [label]: value } });
        if (!(await AO.drawAgain(box, b || typed, since))) { say(AGAIN, box); if (b) b.disabled = false; }
      } catch (e) { say(e.message, box); if (b) b.disabled = false; }
    };
    $$(".toolgauges", page).forEach((box) => {
      $$("input.toolkeep", box).forEach((x) => {
        const go = () => { if (x.value.trim() !== (x.dataset.was || "")) { x.dataset.was = x.value.trim(); keep(box, x.name, x.value.trim(), null, x); } };
        x.addEventListener("change", go);
        x.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); go(); } });
      });
      $$(".toolkeepgone", box).forEach((b) => b.addEventListener("click", () => keep(box, b.dataset.label, "", b)));
    });
    // *Kept reserves*' Clear (§4.2b, TD-3214): the same write keep back sends, every label of the account emptied
    $$(".toolkeptrow .toolkeptclear", page).forEach((b) => b.addEventListener("click", async () => {
      const row = b.closest(".toolkeptrow"), reserves = {};
      (row.dataset.labels || "").split(",").filter(Boolean).forEach((l) => { reserves[l] = ""; });
      b.disabled = true;
      // a press that writes no typed field: the page is drawn again in place, the row gone once the read says so
      try {
        await post("/api/settings/usage", { account: row.dataset.account, reserves });
        if (!(await AO.drawAgain(b, null))) { say(AGAIN, row); b.disabled = false; }
      } catch (e) { say(e.message, row); b.disabled = false; }
    }));
    // Settings: the keys changed since the page drew them, one write each (§4.2b *Controls and verbs*)
    $$("form.toolsettings", page).forEach((f) => {
      $("[data-cancel]", f).addEventListener("click", () => { f.reset(); f.hidden = true; });
      f.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const row = f.closest("[data-login]"), changes = {};
        $$("[name]", f).forEach((x) => { if (x.value !== (x.dataset.was || "")) changes[x.name] = x.value; });
        if (!Object.keys(changes).length) { f.hidden = true; return; }
        sent("/api/tools/login/settings", { login: row.dataset.login, version: row.dataset.version || null, billing: f.dataset.billing || null, changes }, $('[type="submit"]', f));
      });
    });
    // + Add login, Use an existing folder (its folder field), and Add on a found row (§4.2b *How a login is found and made*)
    // the button sits at the tool's heading and its form opens under it, an inset panel (§4.5 screen 16 *Tools*, TD-2900)
    $$("form.tooladdform", page).forEach((f) => {
      const w = f.closest("section"), add = w && $(".tooladd", w);
      const shown = (on) => { f.hidden = !on; if (add) add.setAttribute("aria-expanded", on ? "true" : "false"); };
      if (add) add.addEventListener("click", () => { shown(f.hidden); if (!f.hidden) $("input", f).focus(); });
      $("[data-cancel]", f).addEventListener("click", () => { f.reset(); shown(false); });
      f.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const v = (n) => { const i = $(`[name="${n}"]`, f); return i ? i.value.trim() : ""; };  // a node's form draws no amount (TD-3822)
        const spends = v("billing") === "metered";  // a metered login's fields are sent only while they are drawn
        sent("/api/tools/add", { tool: f.dataset.tool, name: v("name"), path: v("path"), account: v("account"), billing: v("billing"),
          ...(spends ? { prices: v("prices"), amount: v("amount"), window: v("window") } : {}) }, $('[type="submit"]', f));
      });
      const bill = $('[name="billing"]', f), extra = $(".toolmetered", f);
      const metered = () => { if (extra) extra.hidden = bill.value !== "metered"; };
      bill.addEventListener("change", metered);
      f.addEventListener("reset", () => setTimeout(metered));  // a reset clears the fields after its event
    });
    // Add on a found row opens its card's form with the folder filled and identity's billing chosen, which the
    // person can change before Add: offered, never applied (§4.2b *A login's Settings*)
    $$(".tooladdfound", page).forEach((b) => b.addEventListener("click", () => {
      const f = $("form.tooladdform", b.closest("section") || page);
      if (!f) return;
      f.reset();
      $('[name="path"]', f).value = b.dataset.path;
      $('[name="billing"]', f).value = b.dataset.billing || "";
      $('[name="billing"]', f).dispatchEvent(new Event("change"));
      f.hidden = false;
      const add = $(".tooladd", b.closest("section") || page); if (add) add.setAttribute("aria-expanded", "true");
      $('[name="name"]', f).focus();
    }));
  };
  // The Queue page (design §4.5 screen 12, §4.5a *Queue page*; TD-771): the cards (`AO.qcards`), the
  // Recently completed window picker — its choice remembered in this browser, *day* first — a completed
  // line that opens to what was done, `/queue#TD-n` opening the card that holds the entry, and the lists
  // re-read on the poll and on the `queue` event.
  // the Spend page (design §4.5 screen 13, §4.5a *Spend page*; TD-832): every pick is a link carried in the URL,
  // and a press re-reads the body (`part=1`) in place rather than the page; a failed read follows the link
  AO.spend = function () {
    const box = $("#spendpage"); if (!box) return;
    const body = $("#spendbody", box);
    let seq = 0;  // the newest press wins: an older read that lands after it is dropped
    async function go(href, push) {
      const u = new URL(href, location.href), mine = ++seq;
      u.searchParams.set("part", "1");
      try {
        const r = await fetch(u, { headers: { Accept: "text/html" } });
        if (!r.ok) throw new Error(String(r.status));
        const text = await r.text();
        if (mine !== seq) return;
        body.innerHTML = text;
        u.searchParams.delete("part");
        if (push) history.pushState({ spend: 1 }, "", u.pathname + u.search);
      } catch (err) { location.href = href; }
    }
    box.addEventListener("click", (ev) => {
      const a = ev.target.closest("a[data-spend]");
      if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button !== 0) return;
      ev.preventDefault();
      go(a.getAttribute("href"), true);
    });
    window.addEventListener("popstate", () => go(location.href, false));
  };

  AO.queue = function () {
    const box = $("#queuepage"); if (!box) return;
    const lists = $("#queuelists", box);
    const servedHtml = lists.innerHTML;  // before this browser's stored folds are written on it: the first reading's
    // the latest reading's Up next, which a rank move names its neighbours from and moves too (TD-1761)
    const qc = AO.qcards(box, {
      latest: () => (reading ? AO.qModel(reading).uprank : null),
      moved: (order) => { lastMove = Date.now(); setUpnext(order); },
      landed: () => { lastMove = Date.now(); },  // a read that left before the home took the move holds the old order
      refused: (order) => setUpnext(order),
      // the drawn copy's Up next cards, and its stubs, a stubbed Up next (TD-3246) naming its repos (TD-3504)
      mates: () => {
        const got = new Map();
        $$("#qcards > .qcard[data-card]", lists).forEach((c) => got.set(c.dataset.card,
          { repos: (c.dataset.repos || "").split(" ").filter(Boolean), shown: !c.classList.contains("qoff"), el: c }));
        pastOf().forEach((st) => { if (st.group === "up_next" && !got.has(st.id)) got.set(st.id, { repos: st.repos || [], shown: !stubOff(st), el: null }); });
        return got;
      },
      rest: () => readRest(),
    });
    // a group's heading folds or opens it, remembered in this browser (§4.5a *Queue page: group heading*, TD-828);
    // a find opens the groups that hold what it found, without changing what is remembered
    const groupKey = "qgfold";
    function applyGroups() {
      const folded = new Set(store.get(groupKey, [])), finding = !!($("#qfindbox", box) || {}).value;
      $$(".qgroup", box).forEach((g) => {
        // a kept card opens its group as a find does (TD-1468): it needs the person, whatever the fold remembers
        const found = (finding && !!g.querySelector(".qcard:not(.qoff), .qdline:not(.qoff):not([hidden])"))
          || !!g.querySelector(".qcard.g-kept:not(.qoff)");
        const f = folded.has(g.dataset.group) && !found;
        g.classList.toggle("qgfolded", f);
        const h = $(".qghead", g); if (h) h.setAttribute("aria-expanded", f ? "false" : "true");
      });
    }
    function toggleGroup(g, open) {
      const folded = new Set(store.get(groupKey, []));
      if (open === true || (open === undefined && folded.has(g.dataset.group))) folded.delete(g.dataset.group); else folded.add(g.dataset.group);
      store.set(groupKey, [...folded]); applyGroups();
      recount();
    }
    // a card's *Answered for you* and *FYI* each carry Dismiss all over that section's rows on screen (TD-828)
    function wire() {
      // once per button: a patch keeps the nodes it did not change, so a button may outlive many re-reads (TD-1761)
      $$(".qsec .qdismissall", lists).forEach((b) => {
        if (b.dataset.wired) return;
        b.dataset.wired = "1";
        const sec = b.closest(".qsec"), which = sec.dataset.sec;
        AO.dismissOnScreen(b, () => $$(".mailrow:not(.qgone)", sec), which === "fyi" ? "nothing in this FYI to dismiss" : "no answers on screen to dismiss",
          AO.DISMISS_ASK[which], reread);
      });
    }
    // the picks (TD-829): the URL's, applied in the browser; a URL that carries any (but the find's words)
    // becomes the browser's memory (`qpicks`), which `base.html`'s head restores on a bare `/queue`
    let picks = AO.qPicks(location.search);
    const findbox = $("#qfindbox", box), filters = $("#qfilters", box);
    let teams = {};
    try { teams = JSON.parse((filters && filters.dataset.teams) || "{}") || {}; } catch (err) { teams = {}; }
    const remember = () => store.set("qpicks", AO.qQuery({ ...picks, find: "" }).slice("/queue".length));
    if (picks.filter || picks.team.length) remember();
    // each card's find text, built once per card drawn: at load, and for the cards a re-read swaps in (TD-892)
    const finds = new WeakMap();
    const cardFind = (el) => {
      const sig = (el.dataset && el.dataset.entries) || "", got = finds.get(el);
      if (got && got[0] === sig) return got[1];
      const text = AO.qFindText(AO.qCardRows(el));
      finds.set(el, [sig, text]);
      return text;
    };
    // *Matches TD-n, <title>* on a card the find keeps only by an entry it does not draw (TD-3494)
    // a *Matches in <place>: …* line, its typed words marked: text nodes alone
    // `cid`: a card's line is a link to the match on the card's page (TD-3761), opened as its title is; a completed
    // line's, with no `cid`, is plain text
    const drawWhere = (line, where, cid) => {
      line.textContent = "";
      let into = line;
      if (cid && where.place) {
        into = document.createElement("a");
        into.href = `/card/${encodeURIComponent(cid)}?find=${encodeURIComponent(picks.find)}&in=${encodeURIComponent(where.place)}`;
        into.setAttribute("data-cardhref", "");
        line.append(into);
      }
      AO.qWhere(where, picks.find).forEach(([piece, mark]) => {
        if (!mark) { into.append(piece); return; }
        const m = document.createElement("mark"); m.className = "findmark"; m.textContent = piece; into.append(m);
      });
    };
    const drawMatches = () => {
      $$(".qgroup .qcard.tkt, .qgroup .qcard.qstep", lists).forEach((el) => {
        let line = $(".qmatch", el);
        const step = el.classList.contains("qstep");
        const where = hitOf("cards", el.dataset.card || "");
        if (step) {  // a grouped step's line is made here: the page's bytes stay as they were
          if (!(where && where.label)) { if (line) line.remove(); return; }
          if (!line) { line = document.createElement("div"); line.className = "qmatch"; $(".qhead", el).after(line); }
        }
        if (!line) return;
        if (where && where.label) { line.hidden = false; drawWhere(line, where, el.dataset.card); return; }
        const hits = AO.qMatched(AO.qEntries(el), el.dataset.lead, picks.find);
        line.hidden = !hits.length;
        line.textContent = hits.length ? `Matches ${hits[0].s || hits[0].q}, ${hits[0].t}${hits.length > 1 ? ` and ${hits.length - 1} more` : ""}` : "";
      });
      $$(".qdline", lists).forEach((el) => {
        const where = hitOf("lines", el.dataset.key || "");
        let line = $(".qmatch", el);
        if (!(where && where.label)) { if (line) line.remove(); return; }
        if (!line) { line = document.createElement("div"); line.className = "qmatch"; $(".qdhead", el).after(line); }
        drawWhere(line, where);
      });
    };
    // ---- the words of a card's page, asked of the server (§4.5 screen 12 *The find reads the card's page too*,
    // TD-3760). `found` is the last answer, `{q, cards, lines}`; it only adds to what ids and titles show
    let found = null, findFailed = false, findWait = null, findAbort = null, afterFind = null, waitY = null;
    const answered = () => (found && found.q === picks.find ? found : null);
    const hitOf = (map, key) => { const a = answered(); return a && Object.prototype.hasOwnProperty.call(a[map], key) ? a[map][key] : null; };
    // the answer for these words is still to come: a landing and a scroll offset wait for it
    const findOut = () => AO.qAskable(picks.find) && !answered() && !findFailed;
    function findSaid() {
      // made here and never sent: the page's bytes stay as they were
      let fail = $("#qfindfail", box);
      if (!fail && findFailed && filters) {
        fail = document.createElement("div"); fail.className = "qnote"; fail.id = "qfindfail";
        filters.appendChild(fail);
      }
      // after a whole draw the older answer for these words still stands, so the pages were searched once
      if (fail && findFailed) {
        fail.textContent = answered() ? "The cards’ pages could not be read again. Press Enter to try again."
          : "Only ids and titles were searched. Press Enter to try again.";
      }
      if (fail) fail.hidden = !findFailed;
      const none = $("#qnone", lists);
      if (none) none.textContent = findOut() ? "Looking in the cards’ pages…" : "no open card fits these picks";
    }
    async function askFind() {
      clearTimeout(findWait); findWait = null;
      if (findAbort) findAbort.abort();
      findFailed = false;
      const q = picks.find;
      if (!AO.qAskable(q)) { findSaid(); return; }
      const ctl = findAbort = new AbortController();
      const bound = setTimeout(() => ctl.abort(), 10000);
      findSaid();
      let got = null;
      try {
        const res = await fetch(`/api/queue/find?${new URLSearchParams({ q })}`, { cache: "no-store", signal: ctl.signal });
        if (res.ok) got = await res.json();
      } catch (err) { got = null; }
      clearTimeout(bound);
      if (findAbort !== ctl) return;  // a later ask dropped this one
      findAbort = null;
      if (q !== picks.find) return;  // an older answer changes nothing
      if (got && got.q === q) found = got; else findFailed = true;
      apply();
      const land = afterFind; afterFind = null;
      if (land) land();
    }
    // 250 ms after the last key
    function findLater() {
      clearTimeout(findWait);
      findFailed = false;
      findWait = setTimeout(askFind, 250);
    }
    // a wheel, a touch, a press or a key made while the answer is out lets the landing go (a scroll with none of
    // these before it is the browser's own)
    ["wheel", "touchstart", "pointerdown", "keydown"].forEach((ev) =>
      window.addEventListener(ev, () => { afterFind = null; waitY = null; }, { passive: true, capture: true }));
    const card = (el) => ({ kind: "card", status: el.dataset.status || "", director: el.dataset.director !== undefined,
      repos: (el.dataset.repos || "").split(" ").filter(Boolean), find: cardFind(el), hit: hitOf("cards", el.dataset.card || "") !== null });
    // ---- Up next's first thirty, Waiting's first ten and their stubs (§4.5 screen 12 *Up next* and *Waiting*: *Only
    // what is shown*, TD-3246, TD-3330) ----
    // a stubbed page draws each cut group's first cards and holds a stub for each of the rest (`#qcards`' `data-past`,
    // `#qwaiting`'s `data-wpast`); every count counts them, and the rest — every group's — is read once, by
    // `part=1&open=up_next`, on either line or on what needs it
    const upq = () => $("#qcards", lists);
    const stubbed = () => AO.qStubbed(lists);
    const pastOf = () => AO.qPast(lists) || [];
    // the stubs written back, each group's on its own element (`group` marks which)
    const setPast = (arr) => AO.Q_STUBS.forEach(([g, sel, attr]) => {
      const q = $(sel, lists); if (!q) return;
      const mine = arr.filter((x) => (x.group || "up_next") === g);
      if (q.dataset[attr] !== undefined || mine.length) q.dataset[attr] = JSON.stringify(mine);
    });
    const upOrder = () => AO.qOrderOf(lists, "up_next");
    // a group's whole order rewritten: `data-upnext` or `data-waiting`
    const setOrder = (g, order) => {
      const [, sel, , attr] = AO.Q_STUBS.find((x) => x[0] === g) || [];
      const q = sel && $(sel, lists); if (q) q.dataset[attr] = JSON.stringify(order);
    };
    // the box a group's cards are drawn in: Up next's `#qcards`, Waiting's `.qcards`
    const boxIn = (root, g) => (g === "waiting" ? $("#qwaiting .qcards", root) : $("#qcards", root));
    // a stub passes by its repos and flags: it holds no words, so a find leaves every stub
    const stubPass = (st, p) => AO.qPass({ kind: "card", status: st.status || "", director: !!st.director, repos: st.repos || [], find: "" },
      { ...p, find: "" }, teams);
    const stubOff = (st) => !stubPass(st, picks);
    // whether a stub names an id: as its card, as one of its open members, or (`msgs`) as one of its mail items
    const stubNames = (id, msgs) => !!id && pastOf().some((st) => [st.id, ...(st.ids || []), ...(msgs ? [...(st.msgs || []), ...(st.notes || [])] : [])]
      .some((x) => x === id || AO.qIdsHave(x, id)));
    // Recently completed's line stubs (TD-3331): a line stub passes by its repo, never under the switch (no line does),
    // and a find leaves it, as it leaves a card stub; `inWin` whether it is in a window
    const linesPast = () => AO.qLinePast(lists) || [];
    const lineStubOff = (st) => !AO.qPass({ kind: "line", repos: st.repos || [], find: "" }, { ...picks, find: "" }, teams);
    const inWin = (st, w) => (st.w || []).includes(w);
    const lineStubNames = (id) => !!id && linesPast().some((st) => (st.ids || []).some((x) => x === id || AO.qIdsHave(x, id)));
    let askedRest = false, restRead = null, restFailed = false, restoreRead = null;
    // each group's *+n more* line: *+n more up next*, *+n more waiting* (TD-3330), *+n more completed* — the line
    // stubs the picks pass in the window shown (TD-3331)
    function moreLine() {
      [["#qmore", "up_next", "up next"], ["#qwmore", "waiting", "waiting"], ["#qdmore", "completed", "completed"]].forEach(([sel, g, word]) => {
        const b = $(sel, lists); if (!b) return;
        const win = winOnce || store.get("qwin", "day");
        const n = g === "completed" ? linesPast().filter((st) => inWin(st, win) && !lineStubOff(st)).length
          : pastOf().filter((st) => st.group === g && !stubOff(st)).length;
        b.textContent = restRead ? "reading…" : restFailed ? "could not read — press again" : `+${n} more ${word}`;
        b.classList.toggle("qoff", !stubbed() || !n);
      });
    }
    // a press's recount (TD-1461): the summary bar, the legend and the switch's number alone, never the picks' pass —
    // the card stays shown until the next apply
    const summary = (filtered) => AO.qDrawSummary(filters, lists, picks, filtered, (el, p) => AO.qPass(card(el), p, teams), pastOf(), stubPass);
    AO.qRecount = () => { if (filters) summary(AO.qFiltered(picks)); };
    function applyPicks() {
      const filtered = AO.qFiltered(picks);
      $$(".qgroup .qcard", lists).forEach((el) => el.classList.toggle("qoff", !AO.qPass(card(el), picks, teams)));
      drawMatches();
      AO.qStepsDraw(lists);  // the grouped steps count the lines the picks leave (TD-3497)
      // a find that passes a line under the grouped steps' *n more* opens it, to show what it found (TD-3497)
      if (picks.find) $$("details.qsteps-rest", lists).forEach((d) => { if (d.querySelector(".qstep:not(.qoff)")) d.open = true; });
      $$(".qdline", lists).forEach((el) => el.classList.toggle("qoff", !AO.qPass({ kind: "line", repos: [el.dataset.repo || ""], find: el.dataset.find || "",
        hit: hitOf("lines", el.dataset.key || "") !== null }, picks, teams)));
      $$(".qother", lists).forEach((el) => el.classList.toggle("qoff", !AO.qPass({ kind: "other" }, picks, teams)));
      // each group's share, *(n of m)* while anything is picked (§4.5 screen 12 *Groups*)
      const share = (el, shown) => { el.textContent = `(${filtered ? shown + " of " : ""}${el.dataset.of})`; };
      $$(".qgroup", lists).forEach((g) => {
        if (g.dataset.group === "completed") {
          $$(".qghead .qwinword", g).forEach((w) => {
            const s = $(".qshare", w); if (!s) return;
            // the line stubs the picks pass count as its lines (TD-3331)
            share(s, $$(".qdline:not(.qoff)", g).filter((ln) => (ln.dataset.w || "").split(" ").includes(w.dataset.wv))
              .reduce((n, ln) => n + Number(ln.dataset.n || 1), 0)
              + linesPast().filter((st) => inWin(st, w.dataset.wv) && !lineStubOff(st)).reduce((n, st) => n + Number(st.n || 1), 0));
          });
        } else {
          // a group's stubs the picks pass count as its cards (TD-3246, TD-3330)
          const more = pastOf().filter((st) => st.group === g.dataset.group && !stubOff(st)).length;
          const s = $(".qghead .qshare", g); if (s) share(s, $$(".qcard:not(.qoff)", g).length + more);
        }
      });
      // the summary line counts the cards shown, while the Queue is served (TD-1311): unserved, the hidden parts
      // keep their last numbers
      if (filters) summary(filtered);
      // no open card fits: no drawn card and no stub the picks pass is left (TD-3246)
      const none = $("#qnone", lists);
      if (none) none.hidden = !(filtered && !$(".qgroup .qcard:not(.qoff)", lists) && !pastOf().some((st) => !stubOff(st)));
      findSaid();
      moreLine();
      const miss = $("#qfindmiss", lists); if (miss) miss.hidden = (miss.dataset.for || "") !== picks.find;
      if (filters) $$("a.qf[data-k]", filters).forEach((a) => {
        const k = a.dataset.k, v = a.dataset.v;
        const on = k === "all" ? !picks.team.length : k === "filter" ? picks.filter === v : (picks[k] || []).includes(v);
        a.setAttribute(k === "filter" ? "aria-checked" : "aria-pressed", on ? "true" : "false");  // the switch is checked
        a.setAttribute("href", AO.qQuery(picks, k === "all" ? { team: [] } : { [k]: v }));
      });
    }
    // a history entry the page writes while it draws Up next whole carries `qrest`, so a Back load that finds it reads
    // the rest again (TD-3246); one written while it is stubbed carries none
    // (a Back load whose read of the rest failed keeps its mark, `keepRest`, so a later return tries again)
    let keepRest = false;
    const restMark = (st) => { st = { ...(st || {}) }; if (!stubbed()) st.qrest = 1; else if (!keepRest) delete st.qrest; return st; };
    function setPicks(next, push) {
      const was = picks.find;
      picks = next;
      const url = AO.qQuery(picks);
      if (url !== location.pathname + location.search) {
        if (push) history.pushState(restMark(null), "", url + location.hash);
        else history.replaceState(restMark(history.state), "", url + location.hash);
      }
      if (stubbed()) readRest();  // a pick made in the browser reads Up next's rest once (TD-3246)
      if (picks.find !== was) { afterFind = null; findLater(); }
      apply();
    }
    // an id the find names that no open card holds is asked of the server once, for the archive's line
    function held(ref) {
      return $$(".qgroup .qcard:not(.qstand)", lists).some((el) => AO.qRefs((el.dataset.ids || "").split(" ").join(" "))
        .some((r) => r === ref || r.replace(/^.*#/, "") === ref));
    }
    // the window of Recently completed's lines the page holds, and the wider one picked, if any (TD-882)
    const loaded = () => ($("#qcompleted", lists) || { dataset: {} }).dataset.loaded || "day";
    // a window a read answered without (an older home) is not asked again on every apply, only by the poll
    let short = "";
    const loading = () => { const w = AO.qWinFetch(loaded(), store.get("qwin", "day")); return w === short ? "" : w; };
    // a window held for the one apply() that follows: the hash's completed line past the one picked (TD-1762)
    let winOnce = "";
    function apply() {
      qc.applyFolds();
      applyPicks();
      const win = winOnce || store.get("qwin", "day");
      $$(".qwin", box).forEach((b) => b.setAttribute("aria-pressed", b.dataset.win === win ? "true" : "false"));
      $$(".qwinword", box).forEach((el) => (el.hidden = el.dataset.wv !== win));
      let shown = 0;
      $$(".qdline", box).forEach((el) => { el.hidden = !(el.dataset.w || "").split(" ").includes(win); if (!el.hidden) shown++; });
      shown += linesPast().filter((st) => inWin(st, win)).length;  // a window's line stubs are its lines (TD-3331)
      moreLine();  // the window's own line stubs (TD-3331)
      const none = $(".qdnone", box); if (none) none.hidden = shown > 0;
      applyGroups();  // after the window hides its lines, so a find opens only a group it found something in
      recount();
      // a window wider than the lines sent is read once, by the lists' read (TD-882); `base.html`'s head held
      // the lists back until the remembered window is drawn, never *day* first
      // …and kept while the restore's read or Up next's rest is out (TD-3246)
      // (none where the read that is out asks for it already)
      if (loading()) { if (loading() !== winOut) reread(); } else if (!restRead && !restoreRead) delete document.documentElement.dataset.qpend;
    }
    function openLine(line) {
      const body = $(".qdbody", line), head = $(".qdhead", line); if (!body) return;
      body.hidden = !body.hidden; head.setAttribute("aria-expanded", body.hidden ? "false" : "true");
    }
    // an element on a card, opened and scrolled to: an entry's row or header by its id (`TD-n`, or
    // `<repo>#TD-n` where the page writes one bare), else an Inbox item drawn on a row by its id
    function onCard(id) {
      if (!id) return null;
      // a kept or a loose card by its own id first (TD-1468): `loose:other#TD-9` is no anchor, and its bare `TD-9`
      // may be another card's
      const own = $(`.qcard.g-kept[data-card="${CSS.escape(id)}"], .qcard.g-loose[data-card="${CSS.escape(id)}"]`, box);
      if (own) return own;
      // then the ticket card (or a grouped steps' line) holding the entry, which draws no row for it (TD-3494)
      const el = document.getElementById(id) || document.getElementById(id.replace(/^.*#/, ""))
        || $(`.mailrow[data-msg="${CSS.escape(id)}"]`, box) || $(`[data-card="${CSS.escape(id)}"]`, box)
        || $$(".qcard.tkt", box).find((c) => String(c.dataset.notes || "").split(" ").includes(id))
        || $$(".qcard.tkt, .qcard.qstep", box).find((c) => AO.qIdsHave((AO.qEntries(c) || []).map((e) => e.q).join(" "), id));
      return el && box.contains(el) ? el : null;
    }
    // `onCard` for an address or a reference's press: a qualified id (`<repo>#TD-n`) takes the element its bare tail
    // found only where that element's `data-qid`, always written qualified, is the id (§4.10 *A reference is drawn as
    // a link*, TD-2428); a ticket card's data, a stub and a completed line are matched whole already
    function onCardQualified(id) {
      const el = onCard(id);
      if (!el || !id.includes("#") || id.startsWith("loose:")) return el;
      const tail = id.replace(/^.*#/, "");
      return el.id === tail && el.dataset.qid !== id ? null : el;
    }
    // a target a pick hides (`qoff`) is shown by the page without the picks, at the same address — dropped
    // in the browser (TD-829), so it is shown at once and the remembered picks stand
    // On a stubbed Up next the drop is a pick: it reads the rest first, then drops the picks and calls `land` (true
    // returned: the caller lands nothing itself); a failed read still drops them (TD-3246)
    function hidden(el, keep, land) {
      if (!el.closest(".qoff")) return false;
      // the find alone may hide a card its page's words are about to show: the chips and the switch pass it, so the
      // landing waits for the answer, keeping the find where it names the card (TD-3760)
      if (land && findOut() && findAlone(el)) { afterFind = () => { if (!hidden(el.isConnected ? el : document.body, keep, land)) land(); }; return true; }
      const drop = () => {
        picks = AO.qPicks(""); if (findbox) findbox.value = "";
        findFailed = false;  // the words are gone, and the failed read's line with them
        history.replaceState(restMark(history.state), "", `/queue${keep}${location.hash}`);
        apply();
      };
      if (stubbed() && land) { readRest().then(() => { drop(); land(); }); return true; }
      drop();
      return false;
    }
    // whether only the find hides `el`'s card or line: the chips and the switch pass it
    function findAlone(el) {
      const c = el.closest(".qcard, .qdline");
      if (!c) return false;
      const none = { ...picks, find: "" };
      if (c.classList.contains("qdline")) return AO.qPass({ kind: "line", repos: [c.dataset.repo || ""], find: "" }, none, teams);
      return AO.qPass(card(c), none, teams);
    }
    function reveal(el, ring) {
      const g = el.closest(".qgroup"); if (g && g.classList.contains("qgfolded")) toggleGroup(g, true);
      const fold = el.closest("details.qfold"); if (fold && !fold.open) fold.open = true;  // an archived row's ✓ n done
      const more = el.closest("details.qsteps-rest"); if (more && !more.open) more.open = true;  // a line under *n more*
      const rd = el.closest("details.qread"); if (rd && !rd.open) rd.open = true;  // a Read item's fold
      const card = el.closest(".qcard");
      if (card && card.classList.contains("folded")) qc.toggleFold(card);
      el.scrollIntoView({ block: "center" });
      if (ring) { $$(".qring", box).forEach((x) => x.classList.remove("qring")); el.classList.add("qring"); }
    }
    // `/queue#<id>`, the Queue's own *where is TD-n* (§4.5 screen 12 *Addresses*, TD-1762): the card or row that has
    // the id, opened and ringed, the picks hiding it dropped; else the Recently completed line that lists it (the
    // window widened to *month* for that draw where the line is past the one picked); else one read with `find=<id>`,
    // the picks untouched, for the line past the window held or the find's note with its Repo link. An id starting
    // `loose:` is matched whole against the cards and, finding none, ends on the plain `/queue`
    const lineFor = (root, id) => $$(".qdline[data-ids]", root).find((ln) => AO.qIdsHave(ln.dataset.ids, id)) || null;
    function showLine(ln) {
      const wide = !(ln.dataset.w || "").split(" ").includes(store.get("qwin", "day"));
      const land = (l) => { const body = $(".qdbody", l); if (body && body.hidden) openLine(l); reveal(l, true); };
      const key = ln.dataset.key || "";
      const later = () => {  // a stubbed page's drop: the line again once the rest is read and the picks dropped
        winOnce = wide ? "month" : "";
        try { apply(); } finally { winOnce = ""; }
        const l = key && $(`.qdline[data-key="${CSS.escape(key)}"]`, lists); if (l) land(l);
      };
      winOnce = wide ? "month" : "";
      let waits = false;
      try { if (ln.closest(".qoff")) waits = hidden(ln, "", later); else apply(); } finally { winOnce = ""; }
      if (!waits) land(ln);
    }
    // the hash's note, outside the lists so no re-read draws it away; gone with the next address
    function hashMiss(note) { const old = $("#qhashmiss", box); if (old) old.remove(); if (note) lists.before(note); }
    const asked = new Set();  // the addresses read with `find=`, once each: never again on a re-read
    const notes = new Map();  // each address's note, drawn again when the person comes back to it
    async function findHash(id) {
      if (notes.has(id)) { hashMiss(notes.get(id).cloneNode(true)); return; }
      if (asked.has(id)) return;
      asked.add(id);
      try {
        const res = await fetch(`/queue?${new URLSearchParams({ part: "1", win: "month", find: id })}`);
        const fresh = res.ok ? parse(await res.text()) : null;
        if (!fresh || !$("#qcounts", fresh)) { asked.delete(id); return; }
        if (AO.hashId(location.hash) !== id) { asked.delete(id); return; }  // gone on to another address: unread
        if (lineFor(fresh, id)) {
          drawWindow(fresh);
          apply();  // the picks' marks on the lines drawn in, never the find's
          const ln = lineFor(lists, id); if (ln) showLine(ln);
          return;
        }
        const m = $("#qfindmiss", fresh); if (!m) return;
        const n = m.cloneNode(true); n.id = "qhashmiss"; delete n.dataset.for;
        notes.set(id, n.cloneNode(true));
        hashMiss(n); reveal(n, true);
      } catch (err) { asked.delete(id); }
    }
    function showHash() {
      const id = AO.hashId(location.hash);
      hashMiss(null);
      if (!id) return;
      if (id.startsWith("loose:")) {
        const sel = `.qgroup .qcard[data-card="${CSS.escape(id)}"]`, c = $(sel, lists);
        if (!c) { history.replaceState(restMark(history.state), "", location.pathname + location.search); return; }
        if (!hidden(c, "", () => { const x = $(sel, lists); if (x) reveal(x, true); })) reveal(c, true);
        return;
      }
      const el = onCardQualified(id);
      if (el) { if (!hidden(el, "", () => { const x = onCardQualified(id); if (x) reveal(x, true); })) reveal(el, true); return; }
      // a card, an open member or a mail item a stub names: Up next's rest first, then the address again (TD-3246); a
      // failed read drops it, the line saying why
      if (stubbed() && stubNames(id, true)) {
        readRest().then((ok) => { if (ok && AO.hashId(location.hash) === id) showHash(); });
        return;
      }
      const ln = lineFor(lists, id);
      if (ln) { showLine(ln); return; }
      // an entry a line stub names: the rest first, then the completed line's road (TD-3331)
      if (stubbed() && lineStubNames(id)) {
        readRest().then((ok) => { if (ok && AO.hashId(location.hash) === id) showHash(); });
        return;
      }
      findHash(id);
    }
    box.addEventListener("click", (e) => {
      // a board line's *holds* link (§4.5 screen 12 *Three verbs*, TD-1380): its row's anchor, unless a pick hides
      // that card (`qoff`) — then the Repo page on the id, the link's `data-repo-href`; TD-829's drop of the
      // picks stands for every other `#TD-n` press
      const hl = e.target.closest("a.holdsref[data-repo-href]");
      if (hl && (hl.getAttribute("href") || "").startsWith("#")) {
        const hid = AO.hashId(hl.getAttribute("href")), at = onCard(hid);
        // a target a stub names as a card or an open member: the rest first, then the card (TD-3246)
        if (!at && stubbed() && stubNames(hid, false)) {
          e.preventDefault();
          readRest().then((ok) => { const a2 = ok && onCard(hid); if (a2 && !a2.closest(".qoff")) reveal(a2, true); else location.href = hl.dataset.repoHref; });
          return;
        }
        if (!at || at.closest(".qoff")) { e.preventDefault(); location.href = hl.dataset.repoHref; return; }
      }
      // *+n more up next*, *+n more waiting*: the page's rest, every group's (TD-3246, TD-3330)
      // …and *+n more completed* (TD-3331)
      if (e.target.closest("#qmore, #qwmore, #qdmore")) { restFailed = false; readRest(); return; }
      const f = e.target.closest("#qfilters a.qf[data-k]");
      if (f && !(e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) {
        e.preventDefault();
        // **All** clears the chips alone: the switch and the find keep their state (TD-1287)
        if (f.dataset.k === "all") { setPicks({ ...picks, team: [] }, true); return remember(); }
        setPicks(AO.qPicks(AO.qQuery(picks, { [f.dataset.k]: f.dataset.v }).slice("/queue".length)), true);
        return remember();
      }
      const w = e.target.closest(".qwin[data-win]");
      if (w) { store.set("qwin", w.dataset.win); return apply(); }
      const gh = e.target.closest(".qghead");
      if (gh) return toggleGroup(gh.closest(".qgroup"));
      // a reference to an entry, pressed on the Queue: its card opened in the page, no reload (§4.10, TD-2428); a press
      // with a modifier or the middle button is the browser's, as the filter links' is
      const ref = e.target.closest('a.reflink[href^="/queue#"]');
      if (ref && !(e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) {
        e.preventDefault();
        history.pushState(restMark(history.state), "", `/queue${location.search}#${ref.getAttribute("href").slice("/queue#".length)}`);
        showHash();
        return;
      }
      // an item about another row says *on TD-n*: the link scrolls to that row and rings it (§4.5 screen 12)
      const on = e.target.closest("a.qon[data-on]");
      if (on) { const el = onCard(on.dataset.on); if (el) { e.preventDefault(); reveal(el, true); } return; }
      const head = e.target.closest(".qdline.opens > .qdhead");
      if (head && !e.target.closest("a, button")) openLine(head.parentElement);
    });
    // *after TD-n* lights the row it names while it is hovered or focused (§4.5 screen 12 *A card*, TD-1131)
    const lit = (on) => (e) => {
      const a = e.target.closest && e.target.closest(".qafter a.qon[data-on]");
      const el = a && onCard(a.dataset.on);
      if (el) el.classList.toggle("qlit", on);
    };
    box.addEventListener("mouseover", lit(true)); box.addEventListener("mouseout", lit(false));
    box.addEventListener("focusin", lit(true)); box.addEventListener("focusout", lit(false));
    box.addEventListener("keydown", (e) => {
      const key = (e.key === "Enter" || e.key === " ") && e.target.matches;
      if (key && e.target.matches(".qghead")) { e.preventDefault(); return toggleGroup(e.target.closest(".qgroup")); }
      const head = key && e.target.matches(".qdline.opens > .qdhead");
      if (head) { e.preventDefault(); return openLine(e.target.parentElement); }
      // Space toggles the Needs you switch as Enter does (a link answers Enter alone; TD-1287)
      if (e.key === " " && e.target.matches && e.target.matches("#qfilters .qswitch")) { e.preventDefault(); e.target.click(); }
    });
    window.addEventListener("hashchange", showHash);
    window.addEventListener("popstate", () => {
      const was = AO.qQuery(picks);
      picks = AO.qPicks(location.search); if (findbox) findbox.value = picks.find;
      if (picks.filter || picks.team.length) remember(); else store.set("qpicks", "");
      if (AO.qQuery(picks) !== was) { afterFind = null; if (!answered()) findLater(); }
      // a Back or Forward that changes the picks is a pick made in the browser and reads Up next's rest; one that moves
      // only the fragment (an in-page `#id` link's press among them) reads nothing here: `showHash` reads for a target
      // the stubs name, and for no other (TD-3246)
      if (stubbed() && AO.qQuery(picks) !== was) readRest();
      apply();
    });
    let typing = null;
    const typed = () => ({ ...picks, find: String(findbox.value || "").split(/\s+/).filter(Boolean).join(" ") });
    if (findbox) {
      findbox.addEventListener("input", () => {
        if (stubbed()) readRest();  // a find's first keystroke reads Up next's rest (TD-3246)
        clearTimeout(typing);
        typing = setTimeout(() => { typing = null; setPicks(typed(), false); }, 150);
      });
      findbox.form.addEventListener("submit", (e) => {
        e.preventDefault(); clearTimeout(typing);
        const again = findFailed;
        setPicks(typed(), false);
        if (again) askFind();
        // on a stubbed Up next Enter waits for the rest before it decides; a failed read drops it (TD-3246)
        const decide = () => { if (AO.qRefs(AO.entryIds().upper(picks.find)).some((r) => !held(r))) reread(); };
        if (restRead) restRead.then((ok) => { if (ok) decide(); }); else if (!restFailed) decide();
      });
    }
    // ---- the page holds still (§4.5 screen 12 *The page holds still*, TD-1761) ----
    // `reading` is the latest reading (its HTML, parsed, never shown); the lists are the drawn copy
    let reading = null, readingHtml = "", readAt = 0, lastMove = 0;
    // the reading's validator and the find it was read with (§4.5 *Responsiveness* rule 4, TD-3481): set where
    // `reading` is set and nowhere else, dropped by a rank move; `owes` while a press's keep has been live at a send
    // and no body to a read sent with none live is taken yet; `passed` where a patch passed something over
    let tag = "", readFind = "", owes = false, passed = false;
    // the folds and picks the bar was last counted with; null before the boot's first
    let countedWith = null, drawing = false;
    const bar = $("#qbar", box), barWords = bar && $(".qbarw", bar), refreshBtn = bar && $("#qrefresh", bar);
    const parse = (html) => { const t = document.createElement("template"); t.innerHTML = html; const d = document.createElement("div"); d.appendChild(t.content); return d; };
    function setUpnext(rank) {  // the reading's key order, moved: its turns and numbers are counted again
      tag = "";  // reordered in place, it is no longer the copy the server digested
      const q = reading && $("#qcards", reading); if (!q) return;
      const cards = new Map();
      $$(".qcard[data-card]", q).forEach((c) => cards.set(c.dataset.card, { repos: (c.dataset.repos || "").split(" ").filter(Boolean) }));
      (AO.qPast(reading) || []).forEach((st) => { if (st.group === "up_next" && !cards.has(st.id)) cards.set(st.id, { repos: st.repos || [] }); });
      const order = AO.qTurns(rank.map((id) => ({ id, repos: (cards.get(id) || {}).repos || [] })));
      q.dataset.uprank = JSON.stringify(rank); q.dataset.upnext = JSON.stringify(order);
      // a moved card's node in the reading too, so its order is the one the bar reads
      const nums = AO.qNumbers(rank, cards), at = (c) => order.indexOf(c.dataset.card);
      $$(".qcard[data-up]", q).sort((a, b) => at(a) - at(b)).forEach((c) => { q.appendChild(c); AO.qRenumber(c, nums.get(c.dataset.card) || []); });
    }
    // the card the person is on holds (§4.5 screen 12 *The card the person is on holds*): a mouse pointer over it,
    // a touch from `pointerdown` to the press's end, keyboard focus in it, or a menu or a box open on it
    let pointerOn = "", touchOn = "", boxOn = "";
    const cardId = (t) => { const c = t && t.closest && t.closest("#queuelists .qcard[data-card]"); return c ? c.dataset.card : ""; };
    const renamed = new Map();  // a re-topped card's old id → its new one, for a press answered after the re-top
    let freed = "";  // the card a refused press was on: its hold ends for the patch that follows the refusal
    function holds(el) {
      const id = el.dataset.card, a = document.activeElement;
      if (id && id === freed) return false;
      if (el.querySelector(`details.more[open], details.qdots[open], ${AO.qBoxed}`)) return true;
      if (id === boxOn && !!document.querySelector("dialog[open]")) return true;
      // while the page is hidden only a menu or a box holds (§4.5 screen 12 *The card the person is on holds*)
      if (document.hidden) return false;
      if (id === pointerOn || id === touchOn) return true;
      return !!(a && el.contains(a) && a.matches && a.matches(":focus-visible"));
    }
    // a refused press (a 409, a permission's `call` check) ends any hold on its card (§4.5 screen 12 *The person's
    // own press is drawn at once*): the values that waited, its *gone* among them, are drawn with the refusal
    document.addEventListener("ao:refused", (e) => {
      let id = e.detail && e.detail.card; if (!id || !reading) return;
      while (renamed.has(id)) id = renamed.get(id);  // a press sent before its card was re-topped
      const c = $(`.qgroup .qcard[data-card="${CSS.escape(id)}"]`, lists);
      const hadFocus = !!(c && c.contains(document.activeElement));
      freed = id;
      try { patch(); } finally { freed = ""; }
      // a whole patch replaced the pressed control: focus goes back to the card's header
      const n = $(`.qgroup .qcard[data-card="${CSS.escape(id)}"] > .qhead`, lists);
      if (hadFocus && n && !lists.contains(document.activeElement)) n.focus({ preventScroll: true });
    });
    const release = () => { if (reading && (passed || $(".qcard[data-waits]", lists))) patch(); };
    document.addEventListener("ao:holdend", () => setTimeout(release, 0));
    // the pointer leaving a promote line draws what waited on it
    document.addEventListener("pointerout", (e) => {
      const p = e.target.closest && e.target.closest(".qpromote");
      if (p && !(e.relatedTarget && p.contains(e.relatedTarget))) setTimeout(release, 0);
    });
    // a hold that begins — the pointer or a touch coming onto a card, keyboard focus into it, a menu or a box opening on
    // it — makes every whole read already asked a patch, and lets go the place a back-forward return was to take (§4.5
    // *Responsiveness* rule 4, TD-3364); its ending makes nothing whole again
    let restAt = null;
    const begun = () => { gate.held(); restAt = null; };
    document.addEventListener("ao:holdbegin", begun);
    document.addEventListener("pointerover", (e) => {
      if (e.pointerType !== "mouse") return;
      const id = cardId(e.target); if (id === pointerOn) return;
      pointerOn = id; if (id) begun(); release();
    });
    // the pointer leaving the window ends its hold
    document.addEventListener("pointerout", (e) => { if (e.pointerType === "mouse" && !e.relatedTarget && pointerOn) { pointerOn = ""; release(); } });
    document.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") { touchOn = cardId(e.target); if (touchOn) begun(); } });
    lists.addEventListener("focusin", (e) => { if (cardId(e.target) && e.target.matches(":focus-visible")) begun(); });
    const touchEnd = () => { if (touchOn) setTimeout(() => { touchOn = ""; release(); }, 0); };
    document.addEventListener("pointerup", touchEnd); document.addEventListener("pointercancel", touchEnd);
    // the card a box was opened from: a press that opens none leaves no hold behind
    lists.addEventListener("click", (e) => {
      const id = cardId(e.target);
      if (!id || !e.target.closest("button")) return;
      boxOn = id;
      setTimeout(() => { if (!document.querySelector("dialog[open]")) boxOn = ""; else begun(); }, 0);
    }, true);
    lists.addEventListener("focusout", () => setTimeout(release, 0));
    lists.addEventListener("toggle", (e) => {
      if (!e.target.open) setTimeout(release, 0); else if (e.target.matches("details.more, details.qdots") && cardId(e.target)) begun();
    }, true);
    document.addEventListener("close", () => setTimeout(() => { if (!document.querySelector("dialog[open]")) { boxOn = ""; release(); } }, 0), true);
    const unitsOf = (c) => [...c.querySelectorAll(Q_UNITS)].filter((u) => u.closest(".qcard") === c);
    const unitIn = (c, b, k) => unitsOf(c).find((u) => AO.qUnitKey(u) === k && AO.qBlockOf(u) === b) || null;
    // (focus on the card a refused press was on waits for nothing, as its hold; an open words box is never swapped away)
    const quiet = (el) => {
      const a = document.activeElement, mine = !!(a && el.contains(a)) && !(freed && cardId(a) === freed);
      return !mine && !el.querySelector(`details[open].more, details[open].qdots, ${AO.qBoxed}`);
    };
    // what each drawn node was last drawn from, in its compared form, by its key (§4.5 *Responsiveness* rule 4, TD-3364):
    // `card:<id>`, `line:<key>`, `promote:<qid>`, and for a card drawn unit by unit, which is no one reading's copy, its
    // `unit:<id>:…` and `part:<id>:…` in place of its `card:` (while that stands they are the ones in it: `unitRecords`).
    // Moved only where the node is drawn, never compared with a reading that was not
    const applied = new Map();
    const HEAD_PARTS = [".qhead .qmain > .qid", ".qhead .qtitle", ".qhead .qright", ".qcard > .qblock",
      ".qhead .qmain > .qpword", ".qhead .qmain > .qsaid", ".qhead .qmain > .qtally", ".qbody > .qunder",
      ".qbody > .qnotices", ".qbody > .qpart", ".qcard > .qtrack"];
    // what is laid out for the entry that heads the card waits with it where the reading has another lead
    const HEADING = [".qhead .qmain > .qid", ".qhead .qtitle", ".qhead .qmain > .qpword", ".qhead .qmain > .qtally",
      ".qbody > .qpart", ".qcard > .qtrack"];
    // a part of a card by its selector, a `.qcard >` one the card's own child
    const partOf = (c, sel) => (sel.startsWith(".qcard > ") ? $(":scope > " + sel.slice(9), c) : $(sel, c));
    // Up next's numbers are the drawn order's, in a header card's gutter and in a ticket's block
    const placesOf = (card) => $$(".qhead > .qplace, .qblock .qplace", card);
    const keepPlaces = (texts, card) => {
      const b = placesOf(card);
      if (texts.length === b.length) b.forEach((x, i) => { x.textContent = texts[i]; });
    };
    const ofCard = (id, k) => k === `card:${id}` || k.startsWith(`unit:${id}:`) || k.startsWith(`part:${id}:`);
    // a card written in place is no reading's copy: every record under it goes, and the next patch swaps what it draws
    function dropCard(id) { [...applied.keys()].filter((k) => ofCard(id, k)).forEach((k) => applied.delete(k)); }
    function unitRecords(id) {
      const whole = applied.get("card:" + id);
      if (whole === undefined) return;
      applied.delete("card:" + id);
      const c = parse(whole).firstElementChild;
      const put = (k, x) => { if (!applied.has(k)) applied.set(k, x.outerHTML); };
      unitsOf(c).filter((u) => !u.querySelector(Q_UNITS)).forEach((u) => put(`unit:${id}:${AO.qBlockOf(u)}:${AO.qUnitKey(u)}`, u));
      HEAD_PARTS.forEach((sel) => { const x = partOf(c, sel); if (x) put(`part:${id}:${sel}`, x); });
    }
    const lineKey = (el) => "line:" + (el.classList.contains("qother") ? "other:" : "done:") + el.dataset.key;
    const LINES = ".qdline[data-key], .qother[data-key]";
    // the records of a whole draw: every node `from` drew, but the `kept` cards' (by id), which keep their own
    function seed(from, kept) {
      const ids = kept || [];
      [...applied.keys()].filter((k) => !ids.some((id) => ofCard(id, k))).forEach((k) => applied.delete(k));
      const put = (k, el) => { if (!applied.has(k)) applied.set(k, AO.compared(el)); };
      $$(".qgroup .qcard[data-card]", from).filter((c) => !ids.includes(c.dataset.card)).forEach((c) => put("card:" + c.dataset.card, c));
      $$(LINES, from).forEach((el) => put(lineKey(el), el));
      $$(".qpromote[data-qid]", from).forEach((el) => put("promote:" + el.dataset.qid, el));
    }
    // whether the reading's copy of a card the person holds differs from what it was drawn from
    function changed(el, r) {
      const id = el.dataset.card;
      if (applied.has("card:" + id)) return applied.get("card:" + id) !== AO.compared(r);
      return unitsOf(el).filter((u) => !u.querySelector(Q_UNITS)).some((u) => {
        const b = AO.qBlockOf(u), k = AO.qUnitKey(u), ru = unitIn(r, b, k);
        return !!ru && !ru.querySelector(Q_UNITS) && applied.get(`unit:${id}:${b}:${k}`) !== AO.compared(ru);
      }) || HEAD_PARTS.some((sel) => { const b = partOf(r, sel); return !!b && !!partOf(el, sel) && applied.get(`part:${id}:${sel}`) !== AO.compared(b); });
    }
    // a reason typed in a permission's *why?* survives it (TD-1808)
    function swapIn(el, from, key) {  // `el` drawn from `from`'s copy, where that differs from the one it was drawn from
      const form = AO.compared(from);
      if (applied.get(key) === form) return el;
      applied.set(key, form);
      const whys = AO.denyWhys(el), n = from.cloneNode(true);
      el.replaceWith(n); AO.restoreDenyWhys(n, whys);
      return n;
    }
    // a drawn card's values from the reading's card: whole where its group and units are as drawn, else unit by unit
    // and the header's words; never its place, its group's look, its fold or the picks (a patch re-marks no `qoff`)
    function patchCard(el, r, same, errs) {
      let n = el;
      // a words box or a held answer on the card (a refused press on another question ends its hold): drawn unit by
      // unit, round it
      if (same && !el.querySelector(AO.qBoxed)) {
        const id = el.dataset.card;
        n = swapIn(el, r, "card:" + id);
        if (n !== el) {
          const form = applied.get("card:" + id); dropCard(id); applied.set("card:" + id, form);  // its units' are the copy's
          ["folded", "qoff", "qring", "qlit"].forEach((c) => n.classList.toggle(c, el.classList.contains(c)));
          [...n.classList].filter((c) => c.startsWith("g-")).forEach((c) => n.classList.remove(c));
          [...el.classList].filter((c) => c.startsWith("g-")).forEach((c) => n.classList.add(c));
          keepPlaces(placesOf(el).map((x) => x.textContent), n);
        }
      } else {
        unitRecords(el.dataset.card);  // drawn unit by unit now: a later whole patch is never skipped
        unitsOf(el).filter((u) => !u.querySelector(Q_UNITS)).forEach((u) => {
          const k = AO.qUnitKey(u), b = AO.qBlockOf(u), ru = unitIn(r, b, k);
          if (!ru || ru.querySelector(Q_UNITS)) return;
          const key = `unit:${el.dataset.card}:${b}:${k}`;
          if (quiet(u)) swapIn(u, ru, key); else if (applied.get(key) !== AO.compared(ru)) passed = true;
        });
        const moved = el.dataset.lead !== r.dataset.lead, places = placesOf(el).map((x) => x.textContent);
        HEAD_PARTS.forEach((sel) => {
          if (moved && HEADING.includes(sel)) return;
          const a = partOf(el, sel), b = partOf(r, sel);
          if (!a || !b || a.querySelector(Q_UNITS)) return;
          const key = `part:${el.dataset.card}:${sel}`;
          if (quiet(a)) swapIn(a, b, key); else if (applied.get(key) !== AO.compared(b)) passed = true;
        });
        keepPlaces(places, el);
        AO.qLook(el, r);
      }
      if (n !== el || !same || el.querySelector(AO.qBoxed)) { AO.restoreRowErrs(n, errs); AO.remarkPresses(n); AO.reopenFolds(n); }
      return n;
    }
    // the difference the bar counts, between the drawn copy and the held reading, by the folds and the picks as they
    // stand: `patch`'s and `recount`'s (§4.5 *Responsiveness* rule 4, *What the bar leaves out*). `own` the promote
    // lines whose leaving a press here caused
    function count(own) {
      offIn(reading);
      const folded = new Set($$(".qgroup.qgfolded", lists).map((g) => g.dataset.group));
      const rm = AO.qModel(reading, stubOff);
      const diff = AO.qDiff(AO.qModel(lists, stubOff), rm, folded, AO.qOwn, AO.qOwnLive);
      const pd = AO.qPromoteDiff(lists, reading, folded.has("completed"), own);
      diff.new += pd.new; diff.done += pd.done;
      return { folded, rm, diff, pd };
    }
    const countKey = () => JSON.stringify([$$(".qgroup.qgfolded", lists).map((g) => g.dataset.group), picks]);
    // a fold or a pick changes what the bar leaves out, with no read: recounted from the held reading, nothing drawn
    // but the bar
    function recount() {
      if (drawing || countedWith === null || countedWith === countKey() || !reading || !bar || bar.classList.contains("notlive")) return;
      countedWith = countKey();
      // (a promote line a press here took off is its own leaving before a patch has marked it so)
      drawBar(count((k) => {
        const el = $(`.qpromote[data-qid="${CSS.escape(k)}"]`, lists);
        return !!el && (el.dataset.qpleft === "1" || (!!AO.qPromoted[k] && !$(`.qpromote[data-qid="${CSS.escape(k)}"]`, reading)));
      }).diff);
    }
    // a re-read's draw: values patched, *gone* marked, the difference counted in the bar; nothing moves
    function patch() {
      if (!reading) return;
      AO.answersRead(reading, false);
      passed = false;
      const own = AO.qPromoteSettle(lists, reading);
      const { rm, diff, pd } = count(own);
      const errs = AO.rowErrs(lists), byId = new Map();
      $$(".qgroup .qcard[data-card]", reading).forEach((c) => { if (!byId.has(c.dataset.card)) byId.set(c.dataset.card, c); });
      const past = AO.qPast(lists);
      // a re-top's keys first, even on a held card: the card is the reading's from here on
      diff.retop.forEach(([from, to]) => {
        const el = $(`.qgroup .qcard[data-card="${CSS.escape(from)}"]`, lists);
        // a drawn stub's id, open members and place in its group's order are rewritten at once, its place kept
        // (TD-3246, TD-3330)
        const st = !el && past && past.find((x) => x.id === from), r = rm.cards.get(to);
        if (st && r) {
          st.id = to; st.ids = r.stub ? [...(r.stub.ids || [])] : [...r.ids];
          AO.qRename(lists, from, to);
          return;
        }
        if (!el || !byId.has(to)) return;
        dropCard(from); AO.qRetop(el, byId.get(to), lists);
        // the hold the person has on it follows its new id
        renamed.delete(to); renamed.set(from, to);  // its new id never maps on: no chain loops
        if (pointerOn === from) pointerOn = to;
        if (touchOn === from) touchOn = to;
        if (boxOn === from) boxOn = to;
      });
      // a drawn stub's status and director flag are values, patched from the reading's copy of its card (TD-3246)
      if (past) {
        past.forEach((st) => {
          const r = rm.cards.get(st.id); if (!r) return;
          if (r.stub) { st.status = r.stub.status || ""; st.director = !!r.stub.director; return; }
          const n = byId.get(st.id); if (!n) return;
          st.status = n.dataset.status || ""; st.director = n.dataset.director !== undefined;
        });
        setPast(past);
      }
      const drew = new Map();  // each card this patch draws, swapped *whole* or patched by its *units*
      $$(".qgroup .qcard[data-card]", lists).forEach((el) => {
        const r = byId.get(el.dataset.card);
        // a drawn card the reading holds only as a stub: its status and director flag from the stub (TD-3246)
        const st = !r && rm.cards.get(el.dataset.card);
        // (never over a press still kept; where it writes, the card is no reading's copy any more; TD-3364)
        if (st && st.stub) {
          const said = !!st.stub.director, same = (el.dataset.status || "") === (st.stub.status || "") && (el.dataset.director !== undefined) === said
            && AO.qStalledKey(el) === AO.qStubStalledKey(st.stub.status, st.stub.stalled);
          if (holds(el) && !same) passed = true;
          if (holds(el) || AO.qcardKept(el.dataset.card) || same) return;
          AO.qStatusPatch(el, st.stub.status, said, st.stub.stalled); dropCard(el.dataset.card);
          return;
        }
        if (!r || (r.closest(".qgroup") || { dataset: {} }).dataset.group !== (el.closest(".qgroup") || { dataset: {} }).dataset.group) return;
        // a card gone into or out of the grouped steps is another shape: it moves at Refresh (TD-3497)
        if (el.classList.contains("qstep") !== r.classList.contains("qstep")) { passed = true; return; }
        // a held card's words and numbers wait (its *gone* does not), with its mark drawn while they do
        if (holds(el)) { if (changed(el, r)) { el.dataset.waits = "1"; passed = true; } return; }
        delete el.dataset.waits;
        // a press was drawn on it (`AO.qPressDrawn`): swapped whatever the reading holds, the kept presses drawn over it
        if (el.dataset.pressdrawn) { delete el.dataset.pressdrawn; dropCard(el.dataset.card); }
        const n = patchCard(el, r, diff.same.has(el.dataset.card), errs);
        drew.set(n, n === el ? "units" : "whole");
      });
      AO.qcardReapply(lists, reading, drew);
      const gone = new Set(diff.gone.map(([id, k]) => id + "\n" + k)), done = new Set(diff.doneUnits.map(([id, k]) => id + "\n" + k));
      const heads = new Set(diff.doneHeads);
      $$(".qgroup .qcard[data-card]", lists).forEach((c) => {
        unitsOf(c).forEach((u) => {
          const at = c.dataset.card + "\n" + AO.qUnitKey(u);
          AO.qGone(u, gone.has(at) || done.has(at), done.has(at) ? "done" : "");
        });
        const head = [...c.children].find((x) => x.classList.contains("qhead"));
        if (head) AO.qHeadDone(head, heads.has(c.dataset.card));
        if (c.classList.contains("tkt")) AO.qTktMenus(c);
      });
      patchLines();
      patchPromote(pd, own);
      qc.applyFolds();
      if (AO.qRecount) AO.qRecount();
      wire();
      countedWith = countKey();
      drawBar(diff);
    }
    // Recently completed's lines (`data-key`) and the *other work* lines (`.qother`, keyed by the hold's ref) patch
    // as values by key: each keeps its window's `hidden`, the picks' `qoff` and its opened body. A line arriving or
    // ageing out is that group's own place, drawn by Refresh and never counted
    function patchLines() {
      const got = new Map();
      $$(LINES, reading).forEach((r) => { const k = lineKey(r); if (!got.has(k)) got.set(k, r); });
      $$(LINES, lists).forEach((el) => {
        const k = lineKey(el), r = got.get(k);
        if (!r) return;
        if (!quiet(el)) { if (applied.get(k) !== AO.compared(r)) passed = true; return; }
        const open = !!el.querySelector(".qdbody:not([hidden])"), hid = el.hidden, off = el.classList.contains("qoff");
        const n = swapIn(el, r, k);
        if (n === el) return;
        n.hidden = hid; n.classList.toggle("qoff", off);
        if (open) openLine(n);
      });
    }
    // the promote lines (TD-2406): values by key where quiet, *gone — refresh* where the reading dropped one — never
    // one its own press took off, which stays drawn as pressed — and the arrivals and leavings counted in the bar; a
    // press is kept only while the reading offers its commit (`AO.qPromoteSettle`), so a later green commit is patched
    // in as the line's value, and a kept refusal is drawn again on the line put in
    function patchPromote(pd, own) {
      const got = new Map();
      $$(".qpromote[data-qid]", reading).forEach((r) => { if (!got.has(r.dataset.qid)) got.set(r.dataset.qid, r); });
      $$(".qpromote[data-qid]", lists).forEach((el) => {
        const k = el.dataset.qid, r = got.get(k);
        if (AO.qPromoted[k]) { AO.qPromoteDraw(el, AO.qPromoted[k]); return; }
        if (!r && own(k)) return;  // its own leaving: the press's drawing stays until Refresh
        AO.qPromoteGone(el, pd.gone.includes(k));
        if (!r) return;
        // held: its words and its commit wait
        if (!quiet(el) || el.matches(":hover")) { if (applied.get("promote:" + k) !== AO.compared(r)) passed = true; return; }
        if (el.querySelector(".qppress")) applied.delete("promote:" + k);  // a press's drawing is never the reading's
        const n = swapIn(el, r, "promote:" + k);
        if (n !== el) { AO.qPromoteGone(n, pd.gone.includes(k)); AO.qPromoteRestore(n); }
      });
    }
    function drawBar(diff) {
      if (!bar) return;
      const parts = diff ? AO.qBarParts(diff) : [];
      bar.classList.remove("notlive");
      $(".qbarlive", bar).textContent = "● live";
      barWords.innerHTML = "";
      if (!parts.length) barWords.textContent = "· up to date";
      parts.forEach((t) => {
        const sp = document.createElement("span");
        sp.textContent = "· " + t + " ";
        if (t.includes("new ask")) sp.className = "qbarask";
        barWords.appendChild(sp);
      });
      refreshBtn.hidden = !parts.length;
      AO.sayHold();
      AO.qbarFloat(bar, !!parts.length);
    }
    // a reading that fails is not a reading: the bar says how old the last one is, and nothing is drawn
    function notLive() {
      if (!bar) return;
      bar.classList.add("notlive");
      AO.qbarFloat(bar, false);
      $(".qbarlive", bar).textContent = "not live";
      barWords.textContent = `— last read ${readAt ? AO.qAge(Date.now() - readAt) : "never"}`;
    }
    setInterval(() => { if (bar && bar.classList.contains("notlive")) notLive(); }, 10000);
    // the picks on the reading's cards, as on the drawn ones, so a card the picks hide in both counts nothing
    function offIn(root) { $$(".qgroup .qcard", root).forEach((el) => el.classList.toggle("qoff", !AO.qPass(card(el), picks, teams))); }
    // **Refresh**, and each whole draw: the reading swapped in, the folds, menus, row errors and keeps put back, the
    // first card in view kept where it is on the screen (the top of the page stays at the top). `slide` (Refresh):
    // each card whose old or new place is in view slides between them in 200 ms (FLIP), at once under
    // `prefers-reduced-motion`, presses during the slide ignored. `keepOpen` (a hidden page): a card with a menu or a
    // box open keeps its node, placed where the reading puts it, else where it was. A card with a words box in it keeps
    // its node in every whole draw, the boot's too: no reading holds the box (TD-3494)
    const SLIDE_MS = 200;
    let sliding = 0;
    lists.addEventListener("click", (e) => { if (Date.now() < sliding) { e.preventDefault(); e.stopPropagation(); } }, true);
    const drawnCards = () => $$(".qgroup .qcard[data-card]", lists);
    const firstById = (cs) => { const m = new Map(); cs.forEach((c) => { if (!m.has(c.dataset.card)) m.set(c.dataset.card, c); }); return m; };
    function drawWhole(opts) {
      if (!reading) return;
      opts = opts || {};
      const atTop = window.scrollY <= 0;
      const before = drawnCards();
      const edge = AO.qbarEdge(bar);
      const inView = before.filter((c) => { const b = c.getBoundingClientRect(); return b.bottom > edge && b.top < window.innerHeight; });
      const anchorIds = inView.length ? before.slice(before.indexOf(inView[0])).map((c) => c.dataset.card) : [];
      const was = new Map();
      firstById(before).forEach((c, id) => was.set(id, c.getBoundingClientRect().top));
      const focusCard = cardId(document.activeElement);
      const focusIn = !!(document.activeElement && lists.contains(document.activeElement));
      // a hidden page's draw keeps the node of a card with a menu or a box open, and nothing else held; a words box in
      // a card keeps its node in any draw
      const kept = before.filter((c) => c.querySelector(AO.qBoxed) || (opts.keepOpen
        && (c.querySelector("details.more[open], details.qdots[open]") || (c.dataset.card === boxOn && !!document.querySelector("dialog[open]")))))
        .map((c) => {
          let p = c.previousElementSibling; while (p && !p.matches(".qcard[data-card]")) p = p.previousElementSibling;
          const g = c.closest(".qgroup");
          return { node: c, prev: p ? p.dataset.card : "", group: g ? g.dataset.group : "" };
        });
      passed = kept.length > 0;  // a kept node is not the reading's copy
      drawing = true;
      if (picks.find) setTimeout(askFind, 0);  // the answer stands until this draw's own replaces it (TD-3760)
      kept.forEach((k) => k.node.remove());
      const opened = $$(".qdline .qdbody:not([hidden])", lists).map((el) => el.closest(".qdline").dataset.key);
      const menus = AO.openMenus(lists);
      const errs = AO.rowErrs(lists), whys = AO.denyWhys(lists), on = document.activeElement;
      const ring = on && on.matches && on.matches(".mailrow[data-msg]") && lists.contains(on) ? on.dataset.msg : "";
      lists.innerHTML = readingHtml;
      reading = parse(readingHtml);
      seed(reading, kept.map((k) => k.node.dataset.card));
      const tops = new Map();  // per group, the last kept card put at its top: several keep their order
      kept.forEach((k) => {
        const there = $(`.qgroup .qcard[data-card="${CSS.escape(k.node.dataset.card)}"]`, lists);
        if (there) { there.replaceWith(k.node); return; }
        // a kept card the reading holds only as a stub keeps its node at its group's foot, its stub dropped, so it is
        // counted once and the rest never draws it again (TD-3246, TD-3330)
        const past = AO.qPast(lists), was = past && past.find((x) => x.id === k.node.dataset.card), into = was && boxIn(lists, was.group);
        if (into) {
          into.appendChild(k.node); setPast(past.filter((x) => x.id !== k.node.dataset.card));
          return;
        }
        const prev = k.prev && $(`.qgroup .qcard[data-card="${CSS.escape(k.prev)}"]`, lists);
        const q = $(`.qgroup[data-group="${CSS.escape(k.group)}"] .qcards`, lists) || $(".qgroup .qcards", lists);
        const top = tops.get(q);
        if (prev) prev.after(k.node);
        else if (top) top.after(k.node);
        else if (q) q.prepend(k.node);  // its group gone too: the first group's top, never lost with its open menu
        if (!prev && q) tops.set(q, k.node);
      });
      // a card's press still out (TD-1461), before the item's own keep takes a left row out; a kept node keeps its own
      const nodes = new Set(kept.map((k) => k.node));
      AO.qcardReapply(lists, reading, new Map(drawnCards().filter((c) => !nodes.has(c)).map((c) => [c, "whole"])));
      AO.restoreRowErrs(lists, errs); AO.remarkPresses(lists);
      AO.restoreDenyWhys(lists, whys);  // a reason typed in *why?*, and its focus (TD-1808)
      const back = ring && $(`.mailrow[data-msg="${CSS.escape(ring)}"]`, lists);
      if (back) back.focus({ preventScroll: true });
      opened.forEach((k) => { const ln = k && $(`.qdline[data-key="${CSS.escape(k)}"]`, lists); if (ln) openLine(ln); });
      AO.reopenFolds(lists);  // a row's *details* the person opened, filled from what was kept (TD-891)
      AO.reopenMenus(lists, menus);
      AO.qPromoteReapply(lists);  // the promote line's own press (TD-2406)
      apply();
      wire();
      if (!stubbed()) history.replaceState(restMark(history.state), "");
      drawing = false; countedWith = countKey();
      drawBar(null);  // before the scroll is set: the bar's own height changes with its Refresh
      // back from a card's page (‹ Queue, TD-1763): that card at the screen place it had, where it is in the same
      // group; else the stored place is kept and the nearest card after it takes it
      const at = opts.anchor || null;
      const at1 = (id) => $(`.qgroup .qcard[data-card="${CSS.escape(id)}"]`, lists);
      const own = at && at1(at.card), ownG = own && own.closest(".qgroup");
      const take = at && (own && ownG && ownG.dataset.group === at.group ? own : (at.after || []).map(at1).find(Boolean));
      if (take) window.scrollBy(0, take.getBoundingClientRect().top - at.top);
      else if (at) { /* nothing after it is drawn: the scroll stays */ }
      else if (atTop) window.scrollTo(0, 0);
      else {
        const keep = anchorIds.map((id) => $(`.qcard[data-card="${CSS.escape(id)}"]`, lists)).find(Boolean);
        if (keep) window.scrollBy(0, keep.getBoundingClientRect().top - was.get(keep.dataset.card));
      }
      if (focusCard && !back) {
        const same = $(`.qcard[data-card="${CSS.escape(focusCard)}"] > .qhead`, lists);
        // the card that had focus left: focus goes to the next card's header; one still drawn (a hidden page's
        // draw ended its focus hold) gets its focus back on its own header
        const nx = same || anchorIds.slice(anchorIds.indexOf(focusCard) + 1).map((id) => $(`.qcard[data-card="${CSS.escape(id)}"] > .qhead`, lists)).find(Boolean);
        if (nx && (!same || (focusIn && !lists.contains(document.activeElement)))) nx.focus({ preventScroll: true });
      }
      if (opts.slide) slide(was);
    }
    // FLIP: First (the old places, `was`), Last (drawn now), Invert (a transform back to the old place), Play
    function slide(was) {
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
      const h = window.innerHeight, moving = [];
      firstById(drawnCards()).forEach((c, id) => {
        if (!was.has(id)) return;
        const now = c.getBoundingClientRect(), old = was.get(id), dy = old - now.top;
        const seen = (t) => t + now.height > 0 && t < h;
        if (!dy || !(seen(old) || seen(now.top))) return;
        c.style.transition = "none"; c.style.transform = `translateY(${dy}px)`;
        moving.push(c);
      });
      if (!moving.length) return;
      sliding = Date.now() + SLIDE_MS;
      void lists.offsetHeight;  // the inverted places drawn before the play
      moving.forEach((c) => { c.style.transition = `transform ${SLIDE_MS}ms ease`; c.style.transform = ""; });
      setTimeout(() => moving.forEach((c) => { c.style.transition = ""; }), SLIDE_MS + 20);
    }
    if (refreshBtn) refreshBtn.addEventListener("click", () => {
      if ($(AO.qBoxed, lists)) return;  // Refresh cannot be pressed while a box or a held answer is there
      $$("details.more[open], details.qdots[open]", lists).forEach((d) => { d.open = false; });  // Refresh closes menus first
      drawWhole({ slide: true });
    });
    // Recently completed's wider window replaces only that group's lines, in both copies, and releases nothing
    function drawWindow(fresh) {
      const a = $("#qcompleted", lists), b = $("#qcompleted", fresh);
      if (!a || !b) return;
      const opened = $$(".qdline .qdbody:not([hidden])", a).map((el) => el.closest(".qdline").dataset.key);
      const al = $(".qdone", a), bl = $(".qdone", b);
      if (al && bl) {
        $$(LINES, al).forEach((el) => applied.delete(lineKey(el)));
        $$(LINES, bl).forEach((el) => { if (!applied.has(lineKey(el))) applied.set(lineKey(el), AO.compared(el)); });
        al.replaceWith(bl.cloneNode(true));
      }
      a.dataset.loaded = b.dataset.loaded;
      opened.forEach((k) => { const ln = k && $(`.qdline[data-key="${CSS.escape(k)}"]`, a); if (ln) openLine(ln); });
    }
    // the find's note, the one thing a find's read draws (§4.5 screen 12 *Filters*): on no open card, or on a card
    // the drawn copy does not hold yet
    function drawFindMiss(fresh) {
      const a = $("#qfindmiss", lists), b = $("#qfindmiss", fresh);
      if (b) { const n = b.cloneNode(true); if (a) a.replaceWith(n); else { const none = $("#qnone", lists); if (none) none.before(n); } }
      else if (a) a.remove();
      const ref = AO.qRefs(AO.entryIds().upper(picks.find))[0];
      if (ref && !held(ref) && heldIn(fresh, ref)) {
        let m = $("#qfindmiss", lists);
        if (!m) { m = document.createElement("div"); m.className = "qnote qfindmiss"; m.id = "qfindmiss"; const none = $("#qnone", lists); if (none) none.before(m); }
        m.dataset.for = picks.find; m.textContent = `${ref.replace(/^.*#/, "")} is new — Refresh`;
      }
    }
    let winOut = "";  // the window the read that is out asks for
    // the window's lines drawn in; a window the answer came without (an older home) is not asked again on every apply
    const widen = (fresh, win) => { drawWindow(fresh); if (AO.qWinFetch(loaded(), win) === win) short = win; };
    // the held reading's validator, kept with the find it was read with
    const validatedBy = (res, q) => { tag = res.headers.get("ETag") || ""; readFind = q.get("find") || ""; };
    // a re-read's `If-None-Match`: none where its answer may hold what the held reading does not — a read wider than it
    // (a wider window, Up next's rest, a find's), or one made while the drawn page may differ from the reading by what
    // only a patch puts right (a press's keep or drawing, something passed over)
    function validator(q, win) {
      const ok = tag && reading && !owes && !passed && !$(".qcard[data-pressdrawn]", lists)
        && win === (($("#qcompleted", reading) || { dataset: {} }).dataset.loaded || "day")
        && !(q.get("open") === "up_next" && AO.qStubbed(reading))
        && (q.get("find") || "") === readFind;
      return ok ? { "If-None-Match": tag } : {};
    }
    async function read(ask) {
      const sent = Date.now();
      // the lines of the window held, or of the picked one where it is wider (TD-882)
      const win = winOut = AO.qWinFetch(loaded(), store.get("qwin", "day")) || loaded();
      const live = AO.keepLive(); if (live) owes = true;
      try {
        const q = AO.withPress(new URLSearchParams(location.search)); q.set("part", "1"); q.set("win", win);
        // a page that draws Up next whole, or has asked for its rest, reads it whole (TD-3246)
        if (askedRest || !stubbed()) q.set("open", "up_next");
        const res = await fetch(`/queue?${q}`, { cache: "no-store", headers: validator(q, win) });
        // the part the page holds (no body): nothing parsed or compared
        if (res.status === 304) {
          if (sent < lastMove || !reading) return;
          readAt = Date.now();
          if (document.hidden || ask.whole) drawWhole({ keepOpen: true, anchor: ask.anchor });
          else if (bar && bar.classList.contains("notlive")) patch();
          return;
        }
        const html = res.ok ? await res.text() : null;
        const fresh = html === null ? null : parse(html);
        // a page loaded unserved has no chips: the first served read reloads it (nothing was drawn to move)
        if (fresh && $("#qcounts", fresh) && filters && filters.dataset.served === "0") { location.reload(); return; }
        if (!fresh || !$("#qcounts", fresh)) { notLive(); return; }
        if (sent < lastMove) return;  // it left before the last rank move: a stale order never replaces the moved one
        // a reading's shape is its own (TD-3246): a stubbed one on a page drawing Up next whole is dropped, and a whole
        // one on a stubbed page is the rest
        const shaped = AO.qStubbed(fresh);
        if (shaped && !stubbed()) return;
        if (!live) owes = false;  // a body taken, sent with no keep live
        if (!shaped && stubbed()) { if (win !== loaded()) widen(fresh, win); drawFindMiss(fresh); restIn(fresh, html, res, q); return; }
        reading = fresh; readingHtml = html; readAt = Date.now(); validatedBy(res, q);
        const widened = win !== loaded();
        if (widened) widen(fresh, win);
        drawFindMiss(fresh);
        // a page nobody can see draws whole but for a card with a menu or a box open, whose node stays
        // (and so does the reading that answers a return to the tab, before any hold began)
        if (document.hidden || ask.whole) drawWhole({ keepOpen: true, anchor: ask.anchor }); else patch();
        if (widened || $("#qfindmiss", lists)) apply();  // the window's lines and the find's note shown
      } catch (err) { notLive(); /* the next poll tries again */ } finally { winOut = ""; }
    }
    // one read for a burst of moves (§4.5 *Responsiveness* rule 4, TD-3364); one whose time comes while a card is dragged
    // is sent at the drag's end (`dragend`, after `AO.qcards` has taken the card's mark off)
    const gate = AO.readGate({ send: read, blocked: () => !!box.querySelector(".qcard.dragging") });
    const reread = () => gate.ask();
    box.addEventListener("dragend", () => gate.go());
    // ‹ Queue (§4.5 screen 12 *The card's page*, TD-1763): before a card's page opens in this tab (no modifier key,
    // not a middle click) the card and its place on the screen are written to the tab's `sessionStorage`; a
    // back-forward return reads it, clears it, re-reads and draws whole anchored on that card. A plain load ignores
    // and clears it; a back-forward return with none (from a Focus, a holder, a message page) draws whole, keeping scroll
    lists.addEventListener("click", (e) => {
      const a = e.target.closest && e.target.closest("a[data-cardhref]");
      if (!a || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      const c = a.closest(".qgroup .qcard[data-card]"), g = c && c.closest(".qgroup");
      if (!c) return;
      const cs = drawnCards();
      AO.qSess.set(CARD_FROM, { card: c.dataset.card, group: g ? g.dataset.group : "", top: c.getBoundingClientRect().top,
        after: cs.slice(cs.indexOf(c) + 1, cs.indexOf(c) + 41).map((x) => x.dataset.card) });
    });
    window.addEventListener("pageshow", (e) => {
      if (!e.persisted && bootRest) return;  // a Back load with `qrest`: read at boot, below (TD-3246)
      const nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
      const o = AO.qSess.get(CARD_FROM);
      AO.qSess.set(CARD_FROM, null);
      if (!(e.persisted || (nav && nav.type === "back_forward"))) return;
      const at = o && o.card ? o : null;
      // a stored place only the find hides waits for the answer (TD-3760); a restored page holds its last one
      if (!e.persisted && findOut()) {
        const held = at && lists.querySelector(`.qgroup .qcard[data-card="${CSS.escape(at.card)}"]`);
        if (held && held.classList.contains("qoff") && findAlone(held)) { afterFind = () => gate.ask({ whole: true, anchor: at, returned: true }); return; }
      }
      // a stored ‹ Queue place a stub names: Up next's rest first, then that reading drawn whole on the place (TD-3246);
      // the read the return's `visibilitychange` asked becomes a patch, so whichever lands first it is the one whole draw
      if (at && stubbed() && stubNames(at.card, false)) {
        gate.held(); restAt = at;
        readRest().then((ok) => {
          if (ok && restAt === at) drawWhole({ keepOpen: true, anchor: at });
          if (restAt === at) restAt = null;
        });
        return;
      }
      gate.ask({ whole: true, anchor: at, returned: true });
    });
    // returning to the tab re-reads at once and draws whole, unless a hold began before the reading arrived
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) { pointerOn = ""; touchOn = ""; gate.hidden(); return; }
      gate.ask({ whole: !$$(".qgroup .qcard[data-card]", lists).some(holds), returned: true });
    });
    function heldIn(root, ref) {
      return $$(".qgroup .qcard", root).some((el) => AO.qRefs((el.dataset.ids || "").split(" ").join(" "))
        .some((r) => r === ref || r.replace(/^.*#/, "") === ref));
    }
    // ---- Up next's rest (§4.5 screen 12 *Up next*: *Only what is shown*, TD-3246) ----
    // a stand-in: a stub whose card the rest holds as no open card — one quiet line, its id and *done — refresh*, no
    // control; a pick judges it by its stub's repos and flags, and a find by its id alone
    function standIn(st) {
      const n = document.createElement("div");
      n.className = "qcard qstand g-" + (st.group || "up_next");
      n.dataset.card = st.id; n.dataset.ids = (st.ids || []).join(" "); n.dataset.status = st.status || "";
      n.dataset.repos = (st.repos || []).join(" ");
      if (st.director) n.dataset.director = "";
      const h = document.createElement("div"); h.className = "qhead"; h.dataset.qid = st.id;
      const i = document.createElement("span"); i.className = "qid mono"; i.textContent = st.id;
      const w = document.createElement("span"); w.className = "qsub qstandw"; w.textContent = "done — refresh";
      h.appendChild(i); h.appendChild(w); n.appendChild(h);
      return n;
    }
    // the rest, read: the latest reading, and each of the drawn copy's stubs drawn at its place in the drawn order —
    // the reading's card for it wherever the reading holds it, else a stand-in; the line goes, and nothing else that
    // waits is released
    function restIn(fresh, html, res, q) {
      reading = fresh; readingHtml = html; readAt = Date.now(); validatedBy(res, q);
      if (AO.qLinePast(lists) !== null) drawWindow(fresh);  // the window's lines whole, in place of the stubs (TD-3331)
      const stubs = pastOf();
      offIn(reading);
      const rm = AO.qModel(reading), m = AO.qMatch(AO.qModel(lists, stubOff), rm), nodes = new Map();
      $$(".qgroup .qcard[data-card]", reading).forEach((c) => { if (!nodes.has(c.dataset.card)) nodes.set(c.dataset.card, c); });
      // each cut group's stubs at their places in its own order, Waiting's by `data-waiting` (TD-3330)
      AO.Q_STUBS.forEach(([g, sel, attr]) => {
        const sec = $(sel, lists), q = boxIn(lists, g);
        if (q) {
          const byStub = new Map(stubs.filter((st) => st.group === g).map((st) => [st.id, st]));
          const order = AO.qOrderOf(lists, g), drawn = new Map();
          [...q.children].forEach((c) => { if (c.dataset && c.dataset.card && !drawn.has(c.dataset.card)) drawn.set(c.dataset.card, c); });
          let prev = null;
          order.forEach((id, i) => {
            if (drawn.has(id)) { prev = drawn.get(id); return; }
            const st = byStub.get(id); if (!st) return;
            const rid = m.retop.get(id) || id, r = rm.cards.get(rid), src = r && r.group !== "completed" ? nodes.get(rid) : null;
            if (src && rid !== id) { order[i] = rid; AO.qRename(lists, id, rid); }  // under the reading's id, at its place
            const n = src ? src.cloneNode(true) : standIn(st);
            dropCard(id); if (src) applied.set("card:" + rid, AO.compared(src));
            if (prev) prev.after(n); else q.prepend(n);
            prev = n;
          });
          setOrder(g, order);
        }
        if (sec) delete sec.dataset[attr];
      });
      keepRest = false;
      history.replaceState(restMark(history.state), "");
      apply();
      patch();
    }
    // the rest's one read, `part=1&open=up_next`: from the first trigger the page wants Up next whole (`askedRest`), and
    // every later re-read carries `open=up_next`; true once it is drawn, false where the read failed (the line then
    // reads *could not read — press again*)
    function readRest() {
      if (!stubbed()) return Promise.resolve(true);
      askedRest = true;
      if (restRead) return restRead;
      restFailed = false;
      restRead = (async () => {
        let ok = false;
        try {
          const q = new URLSearchParams(location.search); q.set("part", "1"); q.set("win", loaded()); q.set("open", "up_next");
          const res = await fetch(`/queue?${q}`, { cache: "no-store" });
          const html = res.ok ? await res.text() : null;
          const fresh = html === null ? null : parse(html);
          if (fresh && $("#qcounts", fresh) && !AO.qStubbed(fresh)) { ok = true; restRead = null; if (stubbed()) restIn(fresh, html, res, q); }
        } catch (err) { ok = false; }
        restRead = null;
        restFailed = !ok && stubbed();
        if (!ok && !restoreRead) delete document.documentElement.dataset.qpend;
        moreLine();
        return ok;
      })();
      moreLine();
      return restRead;
    }
    // the message page's j / k walk this order: the drawn cards' items the picks pass, and on a stubbed page each
    // stub's items the picks pass at its place in its group's order, `data-waiting` or `data-upnext` (under a find,
    // none; TD-3246, TD-3330)
    AO.qEntryOrder = () => {
      const rows = (c) => $$(".mailrow[data-page]", c).filter((r) => !r.hidden).map((r) => r.dataset.msg);
      const secs = [["waiting", $("#qwaiting", lists)], ["up_next", $("#qupnext", lists)]].filter(([, sec]) => sec), out = [];
      const stubs = new Map(picks.find ? [] : pastOf().map((st) => [st.id, st]));
      const inSec = (c) => secs.some(([, sec]) => sec.contains(c));
      $$(".qgroup .qcard:not(.qoff)", lists).filter((c) => !inSec(c)).forEach((c) => out.push(...rows(c)));
      secs.forEach(([g, sec]) => {
        const nodes = new Map(), seen = new Set();
        $$(".qcard[data-card]", sec).forEach((c) => { if (!nodes.has(c.dataset.card)) nodes.set(c.dataset.card, c); });
        AO.qOrderOf(lists, g).forEach((id) => {
          const c = nodes.get(id), st = stubs.get(id);
          if (c) { seen.add(id); if (!c.classList.contains("qoff")) out.push(...rows(c)); }
          else if (st && st.group === g && !stubOff(st)) out.push(...(st.msgs || []));
        });
        nodes.forEach((c, id) => { if (!seen.has(id) && !c.classList.contains("qoff")) out.push(...rows(c)); });
      });
      return out;
    };
    const navType = ((performance.getEntriesByType && performance.getEntriesByType("navigation")[0]) || {}).type || "";
    // a Back or Forward load of an entry that drew Up next whole reads the rest at once, under the head's hide
    const bootRest = stubbed() && navType === "back_forward" && !!(history.state || {}).qrest;
    // the head restored remembered picks over a page sent with none: one read bounded by them, drawn whole under the
    // hide as a load is; dropped where the picks changed or the page asked for the rest first; past the head's lapse,
    // or failed, it is a pick made in the browser
    const sentPicks = ($("#qcounts", lists) || { dataset: {} }).dataset.sent, madeWith = AO.qQuery({ ...picks, find: "" });
    if (!bootRest && stubbed() && sentPicks !== undefined && sentPicks !== madeWith) {
      restoreRead = (async () => {
        let fresh = null, html = null, res = null;
        const q = new URLSearchParams(location.search); q.set("part", "1"); q.set("win", loaded());
        try {
          res = await fetch(`/queue?${q}`, { cache: "no-store" });
          html = res.ok ? await res.text() : null;
          fresh = html === null ? null : parse(html);
        } catch (err) { fresh = null; }
        restoreRead = null;
        if (askedRest || AO.qQuery({ ...picks, find: "" }) !== madeWith) return;
        if (!fresh || !$("#qcounts", fresh) || !document.documentElement.dataset.qpend) { readRest(); return; }
        reading = fresh; readingHtml = html; readAt = Date.now(); validatedBy(res, q);
        drawWhole();
      })();
    }
    window.addEventListener("pagehide", () => {  // the entry left keeps its `qrest` and its scroll offset
      // left before the answer: the offset still waiting is written back, not where the page stands
      try { history.replaceState({ ...restMark(history.state), qy: window.scrollY, ...(waitY === null ? {} : { qy: waitY }) }, ""); } catch (err) { /* nothing kept */ }
    });
    // the page as served is the first reading (TD-1761)
    readingHtml = servedHtml; reading = $("#qcounts", lists) ? parse(readingHtml) : null;
    if (reading) { seed(reading); tag = lists.dataset.etag || ""; readFind = new URLSearchParams(location.search).get("find") || ""; }
    if (bootRest) {
      keepRest = true;
      document.documentElement.dataset.qpend = "1";
      const st = history.state || {}, o = AO.qSess.get(CARD_FROM);
      AO.qSess.set(CARD_FROM, null);
      readRest().then((ok) => {
        if (!ok) return;  // shown stubbed where the browser put it; its `qrest` stays for a later return
        if (o && o.card) drawWhole({ anchor: o }); else if (typeof st.qy === "number") window.scrollTo(0, st.qy);
      });
    } else history.replaceState(restMark(history.state), "");
    // a Back or Forward load with a find the server is asked for, no `#<id>` and no stored place: the offset the entry
    // holds is applied once the first answer is drawn, whatever the find hides (TD-3760)
    const findNav = (((performance.getEntriesByType && performance.getEntriesByType("navigation")) || [])[0] || {}).type;
    if (findNav === "back_forward" && !location.hash && findOut() && !(AO.qSess.get(CARD_FROM) || {}).card
      && typeof (history.state || {}).qy === "number") {
      waitY = history.state.qy;
      // a failed read keeps it: leaving the page fails the read too, and what is left writes the offset back
      afterFind = () => { if (waitY === null || findFailed) return; window.scrollTo(0, waitY); waitY = null; };
    }
    apply();
    if (picks.find) askFind();
    countedWith = countKey();
    wire();
    showHash();
    setInterval(() => { if (!streamsUp) gate.poll(); }, 30000);  // with a stream, its `rows` re-reads (TD-3217)
    // an Inbox item drawn on a card opens its message page as the Inbox's does: Back returns here, and j / k
    // step through the items this page draws (§4.5 screen 6 *Where a row is drawn*)
    box.addEventListener("click", (e) => {
      const link = e.target.closest(".mailrow a.pagelink");
      const body = !link && e.target.closest(".mailrow[data-page] .body, .mailrow[data-page] > .subj");
      if (!link && !body) return;
      if (body && (e.target.closest("a, summary, button") || String(window.getSelection ? window.getSelection() : "").trim())) return;
      if (link && (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1)) return;
      e.preventDefault();
      AO.openEntry(e.target.closest(".mailrow").dataset.msg);
    });
    // a press on a row drawn here by the Inbox's renderer refreshes this page's lists (TD-771)
    if (typeof AO.refreshInboxPage !== "function") AO.refreshInboxPage = reread;
    AO.pollInboxPage = () => gate.poll();  // the top bar's tick: unasked (TD-3482)
    // the kept rows moved (TD-3192): read again once the build is kept, not on the `queue` event before it
    let rowsRev = null;
    connectEvents((ev) => {
      if (ev.event !== "rows") return;
      if (rowsRev !== null && ev.rev !== rowsRev) gate.moved();
      rowsRev = ev.rev;
    }, "light=1");  // the light stream: this page reads `rows`, `counts`, `usage` and `op` alone (TD-3329)
    // …and on the mail a card carries (§4.5 screen 12, TD-771): the Inbox's counts moved, so a question
    // was asked or answered — read again, as the Inbox does
    let rev = null;
    document.addEventListener("ao:counts", (e) => {
      const r = e.detail && e.detail.rev;
      if (rev !== null && r !== rev) gate.moved();
      rev = r === undefined ? rev : r;
    });
  };

  // the Repo page's windows, narrowest first: the rows of one hold every narrower window's (TD-882)
  AO.REPO_WINDOWS = ["day", "week", "month"];
  AO.TD_ID = AO.entryIds().any;  // an entry's id, as a ledger row carries it
  AO.repo = function () {
    const box = $("#repopage"); if (!box) return;
    const repo = box.dataset.repo, whoKey = "doingwho:" + repo, teamKey = "doingteam:" + repo;
    const lists = $("#repolists"), groups = $("#groups");
    // the facet's *closed* block carries its window (`?win=week#completed`, TD-604): the page's one picker takes it
    const carried = new URLSearchParams(location.search).get("win");
    if (["day", "week", "month"].includes(carried)) store.set("win", carried);
    // `synced`: the load's `layout()` has just run the summaries' pass, which is not run twice (TD-3197)
    function apply(synced) {
      if (synced !== true) syncSummaries();
      applyFolds();
      // Recently completed follows the page's one window picker (§4.5 screen 11 item 3, TD-604)
      const win = store.get("win", "day");
      $$("#completed .wv", box).forEach((el) => (el.hidden = el.dataset.wv !== win));
      $$("#completed .bwin button", box).forEach((b) => b.setAttribute("aria-pressed", b.dataset.win === win ? "true" : "false"));
      // a window wider than the one sent is read once, by the lists' read (§4.5 *Page loads*, TD-882)
      if (loading()) reread();
      // a team pick and a doer pick AND (§4.5a *Repo page: doing filters*, TD-740); *all* is neither
      const who = store.get(whoKey, "");
      const picked = store.get(teamKey, ""), team = $$(".dchips .chip[data-team]", box).some((c) => c.dataset.team === picked) ? picked : "";
      $$(".dchips .chip", box).forEach((c) => {
        const on = c.dataset.team !== undefined ? c.dataset.team === team : c.dataset.who === who && (!!who || !team);
        c.setAttribute("aria-pressed", on ? "true" : "false");
      });
      $$("#doing .drow", box).forEach((r) => (r.hidden = (!!who && r.dataset.who !== who) || (!!team && r.dataset.team !== team)));
      // a pick reads the Doing whole first: only its newest rows were sent (§4.5 *Page loads*, TD-3197)
      if ((who || team) && !opened.has("doing") && $('#doing [data-unfold="doing"][data-unsent]', box)) unfold("doing");
    }
    // Only what is shown (§4.5 *Page loads*, TD-882): a folded list's rows past its fold, and a Recently
    // completed window wider than the one sent (`data-loaded`), come by the lists' read — `win` the window,
    // `open` every list unfolded on this page view and an anchor's id not yet sent — and are kept by each read
    const opened = new Set();
    const sought = new Set();  // an anchor's id is asked for once: one in no list is not asked again
    let want = "", short = "", again = false;
    let boardWant = "";  // a `#board:<key>` not sent, landed on once the panel's whole read answers (TD-3362)
    const loaded = () => ($("#completed", lists) || { dataset: {} }).dataset.loaded || "day";
    const wider = (a, b) => (AO.REPO_WINDOWS.indexOf(b) > AO.REPO_WINDOWS.indexOf(a) ? b : a);
    // the wider window picked, if any; one a read answered without (an older UI) is the poll's to ask again
    const loading = () => { const w = wider(loaded(), store.get("win", "day")); return w === loaded() || w === short ? "" : w; };
    let busy = false;
    let inflight = "";
    async function reread() {
      const win = wider(loaded(), store.get("win", "day")), asked = want;
      const q = AO.withPress(new URLSearchParams({ part: "1", win }));
      const ask = [...opened, ...(asked ? [asked] : [])];
      if (ask.length) q.set("open", ask.join(","));
      // a read already out for the same rows answers this one too; one for other rows is read after it
      if (busy) { if (String(q) !== inflight) again = true; return; }
      busy = true; inflight = String(q);
      let read = false;
      try {
        const res = await fetch(`/repo/${encodeURIComponent(repo)}?${q}`);
        if (res.ok) {
          read = true;
          const kept = AO.denyWhys(lists), open = $$(".secinfo:not([hidden])", lists).map((el) => el.id);
          const errs = AO.rowErrs(lists);  // as the Inbox's swap (rule 4, TD-1321)
          lists.innerHTML = await res.text();
          AO.restoreRowErrs(lists, errs); AO.remarkPresses(lists);
          // the title line and the seams come with the lists (`part=1`): swapped in place, above the cards
          const head = $("#repohead", lists), was = $("#repohead", box);
          if (head && was && was !== head) was.replaceWith(head);
          AO.restoreDenyWhys(lists, kept);
          AO.reopenFolds(lists);  // the board's *not shown* fold, opened for this page view (TD-220)
          open.forEach((id) => { const el = document.getElementById(id); if (el) el.hidden = false; });
          opened.forEach((k) => unfold(k, true));
          apply();
          if (asked && want === asked) { want = ""; showHash(); }  // the anchor's row, now sent
          if (boardWant && ask.includes("waiting")) { boardWant = ""; showHash(); }  // the board line's, read whole
        }
      } catch (err) { /* the next poll tries again */ } finally {
        busy = false; inflight = "";
        if (!read) $$("[data-unsent][disabled]", lists).forEach((b) => (b.disabled = false));  // press again
        // Waiting on you not yet read whole, after a failed read (§4.5a *Repo page, Waiting on you*, TD-3362): its
        // line, and the *not shown* fold shut again with the same words on its summary, are pressed again to read it
        if (!read && opened.has("waiting") && $("[data-waitmore], details.boardfold[data-unsent]", lists)) waitFailed();
        if (read && loaded() !== win) short = win;
        if (again) { again = false; setTimeout(reread, 0); }
      }
    }
    // Waiting on you whole (§4.5 screen 11 *Waiting on you*, TD-3362): its line's press, the *not shown* fold's
    // opening and **show** read the panel — due, coming and the fold — by `open=waiting`, which every later re-read
    // carries until the page is loaded again
    function readWaiting() {
      opened.add("waiting");
      $$("[data-waitmore]", lists).forEach((b) => { b.disabled = true; b.textContent = "reading…"; });
      reread();
    }
    function waitFailed() {
      opened.delete("waiting");  // a press again reads it; the polls meanwhile read the panel as the load sent it
      if (boardWant) { boardWant = ""; const w = $("#waiting", lists); if (w) w.scrollIntoView({ block: "start" }); }
      $$("[data-waitmore]", lists).forEach((b) => { b.disabled = false; b.textContent = "could not read — press again"; });
      $$("details.boardfold[data-unsent]", lists).forEach((d) => {
        const sum = $("summary", d);
        if (!sum) return;
        if (d.open) sum.click();  // shut as the person's own press shuts it, so the polls keep it shut
        if (!$("[data-waiterr]", sum)) sum.insertAdjacentHTML("beforeend", '<span class="st err" data-waiterr> · could not read — press again</span>');
      });
    }
    function unfold(key, read) {
      opened.add(key);
      const b = $(`[data-unfold="${CSS.escape(key)}"]`, box);
      // its rows come first; after a read that still lacks them (an older UI), the button stays to press again
      if (b && b.dataset.unsent !== undefined) { if (!read) { b.disabled = true; reread(); } return; }
      $$(`.rrow.folded[data-list="${CSS.escape(key)}"]`, box).forEach((r) => r.classList.remove("folded"));
      if (b) { b.hidden = true; b.dataset.unfolded = key; }
    }
    // The Technical debt cards (§4.5 screen 11 item 2, TD-770): the Queue's own, folded, opened and moved
    // as on the Queue page (`AO.qcards`)
    const qc = AO.qcards(box);
    const applyFolds = qc.applyFolds, toggleFold = qc.toggleFold;
    // A link to an entry (`/repo/<name>#TD-227`, the Inbox's team start row) names a row its list may
    // have folded, and a hidden row cannot be scrolled to: unfold that list, then go to the row. On the
    // cards, the card that holds the entry is opened first (§4.5a *Repo page: Technical debt cards*).
    function showHash() {
      const id = AO.hashId(location.hash), row = id && document.getElementById(id);
      // the kind bar's `#debt-<kind>` (§4.5 screen 11 *The facet's segments land here*, TD-3488)
      const kind = /^debt-([a-z-]+)$/.exec(id);
      if (kind) return landKind(id, kind[1]);
      // a board line's row (`#board:<key>`, §4.5 screen 11 *Waiting on you*, TD-3362): one not sent reads the panel
      // whole once, then lands on its row, the fold opened where it sits there; one drawn nowhere, on its work
      // order's row in the board's column (`order-board:<key>`) where it is one, else on the heading
      if (/^board:[0-9a-f]{8}$/.test(id)) {
        if (!row && !sought.has(id)) { sought.add(id); boardWant = id; readWaiting(); return; }
        const order = !row && document.getElementById("order-" + id);
        const at = row && lists.contains(row) ? row : order && lists.contains(order) ? order : $("#waiting", lists);
        const fold = at && at !== $("#waiting", lists) && at.closest("details.boardfold, details.bfold");
        if (fold && !fold.open) $("summary", fold).click();  // the person's own opening: the re-reads keep it
        if (at) at.scrollIntoView({ block: at.id === "waiting" ? "start" : "center" });
        return;
      }
      // a row past its list's fold was not sent: the lists' read fetches its list, then lands on it (TD-882)
      if (!row && AO.TD_ID.test(id) && $("#board", lists) && !sought.has(id)) {
        sought.add(id); want = id; return reread();
      }
      if (!row || !box.contains(row)) return;
      const card = row.closest(".qcard");
      if (card && card.classList.contains("folded")) toggleFold(card);
      else if (!card && !row.dataset.list && !row.closest("#board")) return;
      else if (!card && row.dataset.list && row.classList.contains("folded")) unfold(row.dataset.list);
      const fold = row.closest("details.bfold"); if (fold && !fold.open) $("summary", fold).click();  // For you's *no lane takes these*
      row.scrollIntoView({ block: "center" });
    }
    // `#debt-<kind>`: the board names the column or the fold that holds that kind, and its first row there
    // (`data-lands`); a row not sent is read once, its column or *blocked* fold whole, and kept by each read
    // (`opened`). A kind with no entry lands on the section.
    function landKind(hash, kind) {
      let to = null;
      try { to = JSON.parse($("#debtlands", lists).dataset.lands)[kind]; } catch (e) { /* no ledger drawn */ }
      if (!to) { const debt = $("#debt", lists); if (debt) debt.scrollIntoView({ block: "start" }); return; }
      const row = document.getElementById(to.row);
      const key = hash + " " + to.row;  // once per row: the first of a kind changes under a standing page
      if (!row && !sought.has(key)) { sought.add(key); opened.add(to.row); want = hash; return reread(); }
      const at = document.getElementById(to.at);
      if (!at) return;
      // the fold is opened as the person's own press opens it, which the re-reads keep (`AO.reopenFolds`)
      if (at.tagName === "DETAILS" && !at.open) $("summary", at).click();
      at.scrollIntoView({ block: "start" });
      const card = row && row.closest(".qcard.folded");
      if (card) toggleFold(card);
      if (row) row.scrollIntoView({ block: "nearest" });
    }
    // a segment pressed again on this page changes no hash, and lands all the same
    box.addEventListener("click", (e) => {
      const a = e.target.closest('a[href*="#debt-"]');
      if (a && a.pathname === location.pathname && a.hash === location.hash) showHash();
    });
    // the cards' own presses, as on the Org (TD-740); a card's team badge opens the Org filtered to that team
    wireGroups(groups);
    groups.addEventListener("click", (e) => {
      const b = e.target.closest(".badge.team[data-team]");
      if (b && b.dataset.team) { e.preventDefault(); location.href = "/?team=" + encodeURIComponent(b.dataset.team); }
    });
    box.addEventListener("click", (e) => {
      // a facet's selector: `wireGroups` picked it; the window picker moves Recently completed too
      if (e.target.closest(".tsum .seg[data-pick] button")) return apply();
      // Merged's own picker, the page's one window (§4.5 screen 11 *Merged*, TD-903)
      const wb = e.target.closest("#completed .bwin button[data-win]");
      if (wb) { store.set("win", wb.dataset.win); return apply(); }
      const chip = e.target.closest(".dchips .chip");
      if (chip && chip.dataset.team !== undefined) { store.set(teamKey, store.get(teamKey, "") === chip.dataset.team ? "" : chip.dataset.team); return apply(); }
      if (chip) { store.set(whoKey, chip.dataset.who); if (!chip.dataset.who) store.set(teamKey, ""); return apply(); }
      const more = e.target.closest("[data-unfold]");
      if (more) return unfold(more.dataset.unfold);
      if (e.target.closest("[data-waitmore]")) return readWaiting();
      // a board row's team badge: here it opens the Org filtered to that team (in the Inbox it picks the rail)
      const badge = e.target.closest(".mailrow .badge.team[data-team]");
      if (badge && badge.dataset.team) { location.href = "/?team=" + encodeURIComponent(badge.dataset.team); return; }
      const i = e.target.closest(".rsec .imark");
      if (i) { const panel = document.getElementById(i.getAttribute("aria-controls")); if (panel) { panel.hidden = !panel.hidden; i.setAttribute("aria-expanded", panel.hidden ? "false" : "true"); } }
    });
    // the *not shown* fold sent closed with no rows: its opening (a press on it, or **show**) reads them (TD-3362)
    box.addEventListener("toggle", (e) => {
      const d = e.target;
      if (d.matches && d.matches("details.boardfold[data-unsent]") && d.open && !opened.has("waiting")) readWaiting();
    }, true);
    layout();  // the cards' order, the folds and the facets' faces, as the Org draws them
    apply(true);
    showHash();
    window.addEventListener("hashchange", showHash);
    setInterval(reread, 30000);  // the Inbox's poll; the events below are the fast path
    // a press on a row here re-reads the lists (rule 4, TD-1321), as the Inbox's and the Queue's do; the 20 s tick
    // calls this in place of the top bar's count, so it refreshes the count too
    AO.refreshInboxPage = () => { reread(); AO.refreshInboxCount(); };
    // the Org's stream, whole: the cards and headers take its deltas (TD-740), and a burst of
    // deltas is one re-read of the lists, a second and a half after the last
    // Only this repo's news re-reads the lists: its `repos` push, a doing call or a delta of a card on the
    // page — the full stream carries every repo's — and a burst waits at most five seconds (`first`)
    let soon = null, first = 0;
    const root = box.dataset.root || "";
    // the repo's reading and the Queue's are drawn from the UI's kept rows: read again on their `rows`, after the
    // build, never on the `repos` or `queue` event before it (§4.4 *The rows a page draws*, TD-3217)
    let rowsRev = null;
    const mine = (ev) => {
      if (ev.event === "rows") { const moved = rowsRev !== null && ev.rev !== rowsRev; rowsRev = ev.rev; return moved; }
      return ev.event === "doing" || ((ev.event === "session" || ev.event === "gone") && !!$(`#card-${CSS.escape(String(ev.id || ""))}`));
    };
    connectEvents((ev) => {
      const ours = mine(ev);  // before the delta: a card that leaves is still on the page
      groupsEvent(ev, repo);
      if (!ours && !((ev.event === "session") && $(`#card-${CSS.escape(String(ev.id || ""))}`))) return;
      if (!soon) first = Date.now();
      clearTimeout(soon);
      soon = setTimeout(() => { soon = null; reread(); }, Math.max(0, Math.min(1500, first + 5000 - Date.now())));
    });
  };

  // ---- New session: the anchor rule, shown before you press Start ----
  AO.newSession = function () {
    // the form's own Directory field: the top bar's Shell form carries a hidden `dir` of its own, first
    // in the page, which a bare `[name=dir]` found — so a Repo pick wrote there and Start posted the
    // field as the page drew it (found by TD-294 slice 2's browser check)
    const dir = $("form[action='/new'] [name=dir]"), here = $("[name=where][value=here]"), wt = $("[name=where][value=worktree]"), note = $("#occupancy");
    // Declared up here, not beside `nameCheck` below: the occupancy check calls it when it moves
    // the scope to a worktree, and a `const` read before its declaration is a ReferenceError.
    const nm = $("[name=name]"), start = $("button[type=submit]"), nnote = $("#namecheck");
    // after the cut-over the pick is **Login** (§4.9e *A session the person starts*, TD-2068): the same tool pick
    const herechoice = $("#herechoice"), inuse = $("#hereinuse"), profSel = $("#profile") || $("#login");
    const onLogin = !!$("#login"), typedIn = $("#logintyped"), modelIn = $("#model"), modelList = $("#loginmodels");
    // Profile is the one tool pick (§4.5a New session **the form**, TD-284): its last choice is the shell
    const isShell = () => !!profSel && !!profSel.selectedOptions[0] && profSel.selectedOptions[0].dataset.adapter === "shell";
    // the Host pick (TD-284 slice 3): every reading about a place is the picked host's (§4.4a *The New
    // session form on another host*, TD-294) — each read below carries it as `host`
    const hostSel = $("#host");
    const away = () => !!hostSel && hostSel.selectedIndex > 0;
    const hq = () => (away() ? `&host=${encodeURIComponent(hostSel.value)}` : "");
    // Start is refused by either check: a live holder of the name, or an occupied directory that is
    // not a git repo; each sets its own flag and the button follows both
    let nameBlocked = false, dirBlocked = false, missingDir = false, memberBlocked = false;
    // **Where** follows the Repo and the Profile until the person picks it, or the form came filled in
    let whereTouched = !!document.querySelector("form[data-prefilled]");
    // …or a host it cannot reach: a record's host with no live link stays picked and refuses Start
    const hostBlocked = () => !!hostSel && !!hostSel.selectedOptions[0] && hostSel.selectedOptions[0].disabled;
    const gate = () => {
      start.disabled = nameBlocked || dirBlocked || missingDir || hostBlocked() || memberBlocked;
      const hb = $("#hostblock");
      if (hb) hb.innerHTML = hostBlocked() ? `⚠ <b>${esc(hostSel.value)}</b>: ${esc(hostSel.selectedOptions[0].title || "not reachable")} — pick another host to start` : "";
    };
    // **Repo** (§4.5a New session **the form**, TD-284 slice 4): a registered checkout fills `dir`, which
    // is what Start posts; *another directory…* opens the typed path, checked that it is there
    const repoSel = $("#repo"), dirfield = $("#dirfield"), dnote = $("#dircheck");
    const other = () => !repoSel || !!(repoSel.selectedOptions[0] && repoSel.selectedOptions[0].dataset.other);
    let dseq = 0;
    // **Where** offers *Worktree <name> · new* for a git repo only (§4.5a New session **Where**): a typed
    // directory the check reads as no checkout has the choice hidden and *The checkout itself* picked
    // (TD-296 #3); a host that cannot say (`git: null`) leaves it offered
    function offerWorktree(yes) {
      const choice = wt && wt.closest("label"); if (!choice) return;
      choice.hidden = !yes;
      // the form's move, not the person's: no change event, so Where is not marked touched (review of #989)
      if (!yes && wt.checked && here) { here.checked = true; nameCheck(); }
    }
    async function dirCheck() {
      const v = dir.value.trim(), my = ++dseq;
      if (!other() || !v) { missingDir = false; if (dnote) dnote.textContent = ""; offerWorktree(true); gate(); return; }
      try {
        const o = await (await fetch(`/api/dir_check?dir=${encodeURIComponent(v)}${hq()}`)).json();
        if (my !== dseq) return;
        offerWorktree(o.git !== false);
        // a host that did not answer is said, never a refusal: the create's own refusal is Start's
        missingDir = o.exists === false;
        dnote.innerHTML = missingDir ? `⚠ <b>${esc(o.why)}</b>` : o.exists === null ? esc(o.why) : "";
      } catch (e) { missingDir = false; dnote.textContent = ""; }
      gate();
    }
    function applyRepo(fire) {
      if (!repoSel) return;
      dirfield.hidden = !other();
      applyMode();
      if (!other() && dir.value !== repoSel.value) { dir.value = repoSel.value; if (fire) dir.dispatchEvent(new Event("change")); }
      dirCheck();
    }
    // Team narrows the list to its checkouts (its change, or the directory's, re-reads it); a choice
    // it leaves out moves to the first kept. A Team's checkouts are its host's, which the Team pick sets.
    // There is no Project picker (§4.9 *Home and reach*, TD-722): the badge is the directory's repo's.
    function kept() {
      let keep = null;
      const t = teamSel && teamSel.selectedOptions[0];
      if (t && t.value) { try { keep = JSON.parse(t.dataset.dirs || "[]"); } catch (e) { keep = []; } }
      return { keep, names: null };
    }
    function narrowRepos() {
      if (!repoSel) return;
      const { keep: paths, names } = kept();
      for (const o of repoSel.options) {
        if (!o.dataset.other) o.hidden = (!!paths && !paths.includes(o.value)) || (!!names && !names.includes(o.dataset.name));
      }
      const cur = repoSel.selectedOptions[0];
      if (cur && cur.hidden) {
        const first = [...repoSel.options].find((o) => !o.hidden);
        repoSel.value = first ? first.value : "";
        applyRepo(true);
      }
    }
    // a directory set for the person (a Team's or Project's first checkout) is its Repo choice when one
    // is, and is checked as a typed one when not (review of #950)
    function syncRepo() {
      if (!repoSel) return;
      const hit = [...repoSel.options].find((o) => !o.dataset.other && !o.hidden && o.value === dir.value);
      repoSel.value = hit ? hit.value : "";
      applyRepo(false);
    }
    if (repoSel) repoSel.addEventListener("change", () => { applyRepo(true); loadWorktrees(); if (other()) dir.focus(); });
    dir.addEventListener("input", () => { clearTimeout(dir._d); dir._d = setTimeout(dirCheck, 250); });
    // **Where** is worktree-first (§4.5a New session **the form**, TD-284 slice 4): a new worktree for a
    // registered git checkout, the checkout itself for *another directory…* and a shell; Name names
    // the worktree, and the repo's worktrees nobody is in are chips whose press takes its name
    const wtIn = $("[name=worktree]"), chips = $("#wtchips"), chipList = $("#wtchiplist");
    let free = [];
    function defaultWhere(git) {
      if (whereTouched) return;
      const want = !other() && !isShell() && git ? wt : here;
      if (!want.checked && !want.disabled) { want.checked = true; nameCheck(); }
    }
    // the worktree a Name makes is the server's `naming.slug` of it (`[a-z0-9-]`, 32 at most), so the
    // line shows that and the reuse is read on it; a chip's or a Resume's own name goes as it is
    const slugOf = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32).replace(/-+$/, "") || "x";
    function wtName() {
      const n = (wtIn && wtIn.value.trim()) || (nm.value.trim() ? slugOf(nm.value.trim()) : "<name>");
      $$("#wtname, .wtn").forEach((el) => { el.textContent = n; });
      const reuse = free.some((w) => w.name === n);
      const line = $("#wtline");
      if (line) line.dataset.reuse = reuse ? "1" : "";
      const r = $("#wtreuse");
      if (r) r.remove();
      if (reuse && line) line.insertAdjacentHTML("beforeend", `<span id="wtreuse"> · reuses the worktree <code>${esc(n)}</code></span>`);
    }
    let wseq = 0;
    async function loadWorktrees() {
      const my = ++wseq;
      if (other() || !dir.value.trim()) { free = []; chips.hidden = true; wtName(); return; }
      try {
        const o = await (await fetch(`/api/worktrees?repo=${encodeURIComponent(dir.value.trim())}${hq()}`)).json();
        if (my !== wseq) return;
        free = o.worktrees || [];
      } catch (e) { free = []; }
      chipList.innerHTML = free.map((w) => `<button type="button" class="btn sm ghost mono" data-wt="${esc(w.name)}" title="${esc(w.path)}">${esc(w.name)}</button>`).join("");
      chips.hidden = !free.length;
      wtName();
    }
    if (chipList) chipList.addEventListener("click", (e) => {
      const b = e.target.closest("[data-wt]"); if (!b) return;
      nm.value = b.dataset.wt; if (wtIn) wtIn.value = b.dataset.wt;  // reused as it is named, never re-slugged
      wt.checked = true; whereTouched = true;
      nm.dispatchEvent(new Event("change"));
    });
    nm.addEventListener("input", () => { if (wtIn) wtIn.value = ""; wtName(); });
    nm.addEventListener("change", wtName);
    for (const r of document.querySelectorAll("[name=where]")) r.addEventListener("change", () => { whereTouched = true; });
    dir.addEventListener("change", loadWorktrees);
    // a shell has no role, lane or brief: picking it hides them, and the occupancy rule exempts it (§9)
    function applyShell() {
      const sh = isShell();
      for (const f of ["#rolefield", "#lanefield", "#newsaved"]) { const el = $(f); if (el) el.hidden = sh; }
      applyLogin();
      applyMode();
    }
    // the **Login** pick on the picked host (§4.5a New session **the form**, TD-2068): that host's logins, a
    // node's from its last report (TD-2769), or a typed `<tool>:<name>` where there is none to pick; **Model** suggests the
    // families the picked login offers, and a shell or a member line takes neither
    // it opens on the picked team's first login that host holds, else on the one `data-open` names (**Start session**'s
    // landing: the last used of the tool its press starts), else on the first choice, the one last used; a login picked
    // by hand, or a record's, stays until the host moves to one without it (§4.9e, TD-3418)
    let loginLocked = false, loginKept = onLogin && !!profSel.dataset.kept;
    const ownNote = $("#loginown");
    function teamLogin(here) {
      const t = teamSel && teamSel.selectedOptions[0];
      let order = [];
      if (t && t.value) { try { order = JSON.parse(t.dataset.logins || "[]"); } catch (e) { order = []; } }
      for (const key of order) { const hit = here.find((x) => x.value === key); if (hit) return hit; }
      return null;
    }
    function applyLogin() {
      if (!onLogin) return;
      // two hosts may each hold a login of one key, so an option is picked by itself, never by its value
      const host = hostSel ? hostSel.value : "", first = hostSel ? hostSel.options[0].value : "";
      const listed = [...profSel.options].filter((x) => x.dataset.host);
      const here = listed.filter((x) => !hostSel || x.dataset.host === (host || first));
      const typed = [...profSel.options].find((x) => x.dataset.typed);
      for (const x of listed) { x.hidden = !here.includes(x); x.disabled = x.hidden; }
      if (typed) typed.hidden = here.length > 0;
      const cur = profSel.selectedOptions[0];
      if (loginKept && (!cur || cur.hidden)) {  // the host moved: the same login there, where it holds one
        const same = cur && here.find((x) => x.value === cur.value);
        if (same) same.selected = true; else loginKept = false;
      }
      if (!loginKept) {
        const open = profSel.dataset.open && here.find((x) => x.value === profSel.dataset.open);
        const to = teamLogin(here) || open || here[0] || typed; if (to) to.selected = true;
      }
      const o = profSel.selectedOptions[0], isTyped = !!(o && o.dataset.typed);
      profSel.disabled = loginLocked;
      // nothing under a member line, whose login is its team's list's at launch and not the one drawn
      if (ownNote) { ownNote.textContent = (!loginLocked && o && o.dataset.own) || ""; ownNote.hidden = !ownNote.textContent; }
      if (typedIn) { typedIn.parentElement.hidden = !isTyped; typedIn.disabled = !isTyped || loginLocked; typedIn.required = !typedIn.disabled; }
      if (modelIn) modelIn.disabled = isShell() || loginLocked;
      if (modelList) modelList.innerHTML = ((o && o.dataset.models) || "").split(",").filter(Boolean).map((m) => `<option value="${esc(m)}">`).join("");
    }
    if (profSel) profSel.addEventListener("change", () => { loginKept = true; applyShell(); check(); });
    let seq = 0;
    async function check() {
      const v = dir.value.trim(); const my = ++seq;
      if (!v) { note.textContent = ""; here.disabled = false; herechoice.classList.remove("taken"); inuse.hidden = true; dirBlocked = false; gate(); return; }
      try {
        const r = await fetch(`/api/occupancy?dir=${encodeURIComponent(v)}${hq()}`); const o = await r.json();
        if (my !== seq) return;
        if (o.why) {  // the picked host did not answer: said in the note's place, Start left to the create
          note.textContent = o.why; here.disabled = false; herechoice.classList.remove("taken"); inuse.hidden = true;
          dirBlocked = false; gate(); return;
        }
        // an occupied checkout is the Where choice greyed with who is in it, never a warning (TD-277):
        // the form has already picked the worktree; ⚠ only where Start is refused — an occupied
        // directory that is not a git repo has no worktree to go to (shells are exempt, §9)
        // …and a shell may share it (§9: shells never hold the slot), so for one it is only said
        const held = !!(o.occupants && o.occupants.length), taken = held && !isShell();
        here.disabled = taken; herechoice.classList.toggle("taken", taken);
        inuse.hidden = !held; inuse.textContent = held ? (o.seat || `in use by ${o.occupants.join(", ")}`) : "";  // a seat says so (TD-387)
        if (taken && o.git) { wt.checked = true; nameCheck(); }  // the scope moved to the repo
        else defaultWhere(o.git);
        dirBlocked = taken && !o.git;
        if (dirBlocked) note.innerHTML = `⚠ <b>in use</b> by ${esc(o.occupants.join(", "))} and not a git repo, so there is no worktree to start in — one agent session per directory (§9)`;
        else note.textContent = taken ? "a git repo: a new worktree is selected" : held ? "a shell may share the checkout" : o.git ? "free · a git repo, so a worktree is available" : (o.dir ? "free" : "");
        gate();
      } catch (e) { note.textContent = ""; here.disabled = false; dirBlocked = false; gate(); }
    }
    dir.addEventListener("input", () => { clearTimeout(dir._t); dir._t = setTimeout(check, 250); });
    dir.addEventListener("change", check);

    // Role presets and the Controllers prefill follow the directory (design §4.5a, §4.8 "Defaults
    // fill membership at launch"): the repo's `.shiftlead.yml` may redefine a preset or add one, and
    // name who may act on a session started there. The list is rebuilt from /api/roles as the
    // directory changes; the picker's ticks come from the role's `controllers:` when it has any,
    // else the repo's, and a person's untick after that is a decision the form keeps.
    const role = $("#role"), rnote = $("#rolenote"), picker = $("#controllers"), grants = $("#grants");
    let rseq = 0;
    function tickControllers(names) {
      for (const c of picker.querySelectorAll("[name=controller]")) c.checked = names.includes(c.dataset.name) || names.includes(c.value);
    }
    // design §4.5a New session **Grants** checkboxes: the preset's grants used to apply unseen.
    // Ticked from the role, so a person sees the one power in the system before pressing Start —
    // and an untick after that is a decision the form keeps, exactly as Controllers works.
    function tickGrants(names) {
      if (grants) for (const g of grants.querySelectorAll("[name=grant]")) g.checked = names.includes(g.value);
    }
    function applyRole() {
      const o = role.selectedOptions[0]; if (!o) return;
      const own = (o.dataset.controllers || "").split(",").filter(Boolean);
      tickControllers(own.length ? own : (picker.dataset.default || "").split(",").filter(Boolean));
      tickTeamManager();  // a picked team's manager stays ticked through the role's ticks (TD-296 #8)
      tickGrants((o.dataset.grants || "").split(",").filter(Boolean));
      $("[name=lane]").placeholder = o.dataset.lane || "free-pick or design-first · owner:<word>";
    }
    async function loadRoles() {
      const v = dir.value.trim(); const my = ++rseq;
      try {
        const o = await (await fetch(`/api/roles?dir=${encodeURIComponent(v)}${hq()}`)).json();
        if (my !== rseq) return;
        const keep = role.value;
        role.innerHTML = `<option value="" data-interactive="1">Interactive</option>`;
        for (const r of o.roles) {
          const opt = document.createElement("option");
          opt.value = r.name; opt.dataset.lane = r.lane.join(", "); opt.dataset.controllers = r.controllers.join(",");
          opt.dataset.grants = (r.grants || []).join(",");
          opt.textContent = `${r.name} · unattended`;
          opt.title = `${r.source}` + (r.grants.length ? ` · grants ${r.grants.join(", ")}` : "");
          role.appendChild(opt);
        }
        role.value = [...role.options].some((x) => x.value === keep) ? keep : "";
        picker.dataset.default = (o.controllers || []).join(",");
        rnote.textContent = o.error ? `⚠ ${o.error}` : (o.file ? `roles from ${o.file}` : "a role fills the brief, lane, grants and profile it names; each can be edited before Start");
        teamRoles();
        applyRole();
        applyMode();
      } catch (e) { /* the built-ins rendered with the page still stand */ }
    }
    role.addEventListener("change", applyRole);
    // §4.5a *New session* **Saved ▾** (§4.5 *Saved prompts*, TD-3248): the folder read at each opening — *no saved
    // prompts* should it have emptied — each row its title, one that does not read drawn with why and disabled; a
    // pick puts the body in the Opening prompt as the composer takes one (`AO.insertSaved`), and nothing is sent
    const saved = $("#newsaved"), savedMenu = $("#newsavedmenu");
    let savedRows = [];
    if (saved) saved.addEventListener("toggle", async () => {
      if (!saved.open) return;
      savedMenu.innerHTML = `<span class="note">reading…</span>`;
      try {
        const o = await (await fetch("/api/saved_prompts")).json();
        savedRows = o.rows || [];
      } catch (e) { savedRows = []; }
      savedMenu.innerHTML = savedRows.length ? savedRows.map((r, i) => r.error
        ? `<button type="button" role="menuitem" disabled>${esc(r.file)} — ${esc(r.error)}</button>`
        : `<button type="button" role="menuitem" data-i="${i}" title="${esc(r.opening)}">${esc(r.title)}</button>`).join("")
        : `<span class="note">no saved prompts</span>`;
    });
    if (savedMenu) savedMenu.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-i]"); if (!b) return;
      const r = savedRows[Number(b.dataset.i)]; saved.open = false;
      if (r) AO.insertSaved($("[name=prompt]"), r.body);
    });
    // **Role** decides the mode (§4.5a New session **the form**, TD-284 slice 5): *Interactive* is the
    // person's own; a role runs unattended unless the person says *run it under me instead*; a role in
    // *another directory…* runs under you only, and a shell has neither. The posted `unattended` is
    // this, and At and Until are drawn only for an unattended pick.
    const unIn = $("[name=unattended]"), when = $("#whenfields"), rmode = $("#rolemode");
    let underMe = !!(unIn && unIn.dataset.under);
    function applyMode() {
      if (!unIn) return;
      const o = role.selectedOptions[0], interactive = !o || !o.value, shell = isShell(), outside = other();
      const un = !interactive && !shell && !outside && !underMe;
      unIn.value = un ? "on" : "";
      applyMember();
      // hidden, At and Until post nothing: a time typed before the pick moved is not a refusal (review of #952)
      if (when) { when.hidden = !un; for (const i of when.querySelectorAll("input")) i.disabled = !un; }
      if (!rmode) return;
      if (shell) rmode.textContent = "";
      else if (interactive) rmode.textContent = "yours: never paused, sent to, or killed by a policy";
      else if (outside) rmode.textContent = "runs under you: a directory outside a registered repo has no unattended mode";
      else if (memberLines().length && !underMe) rmode.innerHTML = `a member of ${esc(teamSel.value)}: runs unattended, policies apply — <a href="#" data-mode="me">run it under me instead</a>`;
      else rmode.innerHTML = underMe
        ? `runs under you — <a href="#" data-mode="un">make it unattended</a>`
        : `runs unattended: policies apply — <a href="#" data-mode="me">run it under me instead</a>`;
    }
    // New session's **member line** fill + **keep as a team member** (design §4.5a, §4.9 *A member started
    // from the form*, TD-1167): under a Team pick, a Role one of its member lines names fills the form from
    // that line as `ao team start` creates its next member (`/api/team_line`), and Start posts `line`, which
    // the server starts through `ao team add`'s road — a run-only member, or ticked, the line's **+**. A role
    // with two lines offers each by its name; a team not running refuses Start and offers the team's Start.
    const memberField = $("#memberfield"), linePick = $("#linepick"), lineIn = $("[name=line]");
    const keepIn = $("#keep"), mnote = $("#membernote");
    const laneIn = $("[name=lane]"), promptIn = $("[name=prompt]");
    let lineKey = "", lineGot = null, lseq = 0;
    function memberLines() {
      const o = teamSel && teamSel.selectedOptions[0];
      // *another directory…* runs under you only, and a Resume is its record's: neither starts a member
      const res = $("[name=resume]");
      if (!o || !o.value || !role.value || isShell() || other() || (res && res.value.trim())) return [];
      let ls = [];
      try { ls = JSON.parse(o.dataset.lines || "[]"); } catch (e) { ls = []; }
      return ls.filter((l) => l.role === role.value);
    }
    function lockLine(on) {
      // a kept member is the line's (§4.9): named and filled from it alone, so its fields are drawn locked
      for (const el of [nm, laneIn, promptIn]) if (el) el.readOnly = on;
      // after the cut-over a member's login is picked from its team's list at launch: the pick is locked
      if (onLogin) { loginLocked = !!(memberLines().length && !underMe); applyLogin(); }
      else if (profSel) profSel.disabled = on;
    }
    function memberNote() {
      if (!mnote) return;
      const team = teamSel.value, why = lineGot ? (lineGot.why || lineGot.not_running) : "";
      memberBlocked = !!why;
      if (why) mnote.innerHTML = `⚠ <b>${esc(why)}</b>` + (lineGot.not_running && !lineGot.why ? ` <button type="button" class="btn sm" id="memberteamstart">Start ${esc(team)}</button>` : "");
      else if (keepIn && keepIn.checked) mnote.textContent = "a kept member is the line's: change the line in the definition";
      else if (lineGot) mnote.textContent = `the line's next member, for this run: it ends with ${team}'s run and is never replayed`;
      else mnote.textContent = "";
      gate();
    }
    async function loadLine(team, line) {
      const my = ++lseq;
      lineGot = null; memberNote(); memberBlocked = true; gate();  // Start waits for the line's reading
      let got = { why: `${team} did not answer` };
      try { got = await (await fetch(`/api/team_line?team=${encodeURIComponent(team)}&line=${encodeURIComponent(line)}`)).json(); } catch (e) { /* said below */ }
      if (my !== lseq) return;
      lineGot = got;
      if (!got.why) {
        nm.value = got.name || nm.value;
        if (profSel && !onLogin) profSel.value = [...profSel.options].some((x) => x.value === got.profile) ? got.profile : "";
        if (laneIn) laneIn.value = (got.lane || []).join(", ");
        if (promptIn) promptIn.value = got.prompt || "";
        tickGrants(got.grants || []);
        nm.dispatchEvent(new Event("change"));
      }
      memberNote();
    }
    function applyMember() {
      if (!memberField) return;
      const ls = underMe ? [] : memberLines();
      memberField.hidden = !ls.length;
      if (!ls.length) {
        lineIn.value = ""; lineKey = ""; lineGot = null; lseq++;
        lockLine(false); memberBlocked = false; gate();
        return;
      }
      const keep = [...linePick.options].map((x) => x.value).join(",") === ls.map((l) => l.line).join(",") ? linePick.value : ls[0].line;
      linePick.innerHTML = ls.map((l) => `<option value="${esc(l.line)}">${esc(l.role)} · ${esc(l.line)}</option>`).join("");
      linePick.value = keep; linePick.hidden = ls.length < 2;
      lineIn.value = linePick.value;
      lockLine(!!(keepIn && keepIn.checked));
      const key = `${teamSel.value}|${lineIn.value}`;
      if (key !== lineKey) { lineKey = key; loadLine(teamSel.value, lineIn.value); } else memberNote();
    }
    if (linePick) linePick.addEventListener("change", applyMember);
    if (keepIn) keepIn.addEventListener("change", applyMember);
    if (mnote) mnote.addEventListener("click", async (e) => {
      const b = e.target.closest("#memberteamstart"); if (!b) return;
      const team = teamSel.value; b.disabled = true;
      await AO.timePress("team_start", async (clock) => {
      try {
        const r = await clock.fetch(`/api/teams/${encodeURIComponent(team)}/start`, { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
        let o = {}; try { o = await r.json(); } catch (x) { o = {}; }
        if (!r.ok) { mnote.innerHTML = `⚠ <b>${esc(o.detail || r.statusText)}</b>`; return; }
        lineKey = ""; applyMember();  // the line read again: the team's run now holds the member
      } catch (x) { b.disabled = false; }
      });
    });
    if (rmode) rmode.addEventListener("click", (e) => {
      const a = e.target.closest("[data-mode]"); if (!a) return;
      e.preventDefault(); underMe = a.dataset.mode === "me"; applyMode();
    });
    role.addEventListener("change", () => { if (teamSel && teamSel.value) underMe = !memberLines().length; applyMode(); });
    dir.addEventListener("change", loadRoles);
    dir.addEventListener("input", () => { clearTimeout(dir._r); dir._r = setTimeout(loadRoles, 400); });

    // One name, one session (design §4.1, §9 invariant 12): say what Start would do before it is
    // pressed — a live holder is a refusal, so offer Switch to instead; an exited one is replaced
    // and its run log kept. Same texts as `ao new` prints: the agent composes them (TD-030).
    let nseq = 0;
    async function nameCheck() {
      const mine = ++nseq, n = nm.value.trim(), d = dir.value.trim();
      const worktree = $("[name=where][value=worktree]").checked;
      if (!n || !d) { nnote.textContent = ""; nameBlocked = false; gate(); return; }
      try {
        const q = `dir=${encodeURIComponent(d)}&name=${encodeURIComponent(n)}&worktree=${worktree}`
          + (away() ? `&host=${encodeURIComponent(hostSel.value)}` : "");
        const o = await (await fetch(`/api/name_check?${q}`)).json();
        if (mine !== nseq) return;
        nameBlocked = o.verdict === "live"; gate();
        if (o.verdict === "live") {
          const to = o.holder_state === "unrecorded" ? "" : ` <a class="btn sm primary" href="/focus/${encodeURIComponent(o.holder)}">Switch to</a>`;
          nnote.innerHTML = `⚠ <b>${esc(o.message)}</b>${to}`;
        } else if (o.verdict === "suspended") {
          // design §4.8a *An alarm's answers* (TD-077 a2): **a person's create is the lift**, which
          // is why Start stays enabled here where a `live` holder disables it. The agent's own
          // sentence is printed as it wrote it — the why, the when and the two ways out are all in
          // it, and a page that recomposed them from parts is how two surfaces come to say
          // different things about one record. The frame is all this adds: what pressing Start does.
          nnote.innerHTML = `⚠ <b>${esc(o.message)}</b><br>Starting it here <b>lifts the suspension</b>`
            + ` — that is a person's act, and yours.${o.holder ? ` <a class="btn sm" href="/focus/${encodeURIComponent(o.holder)}">Look at it first</a>` : ""}`;
        } else nnote.innerHTML = o.verdict === "supersede" ? esc(o.message) : "";
      } catch (e) { nnote.textContent = ""; nameBlocked = false; gate(); }
    }
    nm.addEventListener("input", () => { clearTimeout(nm._t); nm._t = setTimeout(nameCheck, 250); });
    nm.addEventListener("change", nameCheck);
    dir.addEventListener("change", nameCheck);
    for (const r of document.querySelectorAll("[name=where]")) r.addEventListener("change", nameCheck);
    // a Host change re-reads every reading: the Repo list first — a Repo the new host does not list is
    // cleared to its first, or to *another directory…* — then all that follow the directory (TD-294)
    const rnoteRepo = $("#reponote");
    let hseq = 0;
    async function loadRepos() {
      if (!repoSel) return;
      const my = ++hseq, h = hostSel.value;
      let o = { repos: [], why: "" };
      try { o = await (await fetch(`/api/repos?host=${encodeURIComponent(h)}`)).json(); } catch (e) { o = { repos: [], why: `${h} did not answer` }; }
      if (my !== hseq) return;
      const last = [...repoSel.options].find((x) => x.dataset.other), cur = repoSel.value;
      for (const x of [...repoSel.options]) if (!x.dataset.other) x.remove();
      for (const r of o.repos) {
        const opt = document.createElement("option");
        opt.value = r.path; opt.dataset.name = r.name; opt.textContent = `${r.name} · ${r.path}`;
        repoSel.insertBefore(opt, last);
      }
      if (rnoteRepo) rnoteRepo.innerHTML = o.why ? `⚠ ${esc(o.why)}: type the directory`
        : o.repos.length ? `a registered checkout on ${esc(o.host || h)}. The list ends with <i>another directory…</i> — a typed path, for a shell or a directory outside any repo`
        : `no repo is registered on ${esc(o.host || h)}: type the directory`;
      // the choice kept is the one picked, else the directory set for the person (a Team's checkout)
      const want = [cur, dir.value.trim()].find((p) => p && o.repos.some((r) => r.path === p));
      // a typed directory stays typed: *another directory…* is kept rather than replaced by a repo
      const typed = !cur && !!dir.value.trim();
      repoSel.value = want || (typed || !o.repos.length ? "" : o.repos[0].path);
      narrowRepos();
      applyRepo(false);
      dir.dispatchEvent(new Event("change"));  // the occupancy, the roles, the chips, the name, the team line
    }
    // the picked host's room (§4.5a New session **Room**, TD-2887): a note under Start that disables nothing
    const roomNote = $("#roomnote");
    let roomSeq = 0;
    async function loadRoom() {
      if (!roomNote) return;
      const my = ++roomSeq, h = hostSel ? hostSel.value : "";
      let o = { note: "" };
      try { o = await (await fetch(`/api/room?host=${encodeURIComponent(h)}`)).json(); } catch (e) { o = { note: "" }; }
      if (my !== roomSeq) return;
      roomNote.textContent = o.note || "";
    }
    loadRoom();
    if (hostSel) hostSel.addEventListener("change", () => { gate(); applyLogin(); loadRepos(); loadRoom(); });
    // The Directory list's suggestions: the registered repos and recent directories, which a Team pick
    // narrows to its checkouts and *none* restores
    const datalist = $("#recent");
    const allDirs = $$("option", datalist).map((o) => o.value);
    const options = (vals) => (datalist.innerHTML = vals.map((v) => `<option value="${esc(v)}">`).join(""));

    // The Team picker (design §4.5a New session **Team**, §4.9 *A person in the team*, TD-173):
    // the team's checkouts in the Directory list, Role narrowed to its roles plus `plain`, its live
    // manager ticked under Controllers, a role started under you, and the reader its held PRs get — the
    // one line /api/team_review answers for the team and the directory. "none" undoes all but the
    // ticks, which are the person's by then.
    const teamSel = $("#team"), tnote = $("#teamnote");
    const TNOTE = tnote ? tnote.textContent : "";
    let tseq = 0;
    function teamRoles() {
      const o = teamSel && teamSel.selectedOptions[0];
      const keep = o && o.value ? ["", "plain", ...(o.dataset.roles || "").split(",").filter(Boolean)] : null;
      for (const r of role.options) r.hidden = !!keep && !keep.includes(r.value);
      if (keep && !keep.includes(role.value)) { role.value = ""; applyRole(); applyMode(); }
    }
    async function teamLine() {
      const o = teamSel.selectedOptions[0]; const my = ++tseq;
      if (!o || !o.value) { tnote.textContent = TNOTE; return; }
      try {
        const got = await (await fetch(`/api/team_review?team=${encodeURIComponent(o.value)}&dir=${encodeURIComponent(dir.value.trim())}${hq()}`)).json();
        if (my === tseq) tnote.textContent = got.line || TNOTE;
      } catch (e) { /* the default note stands */ }
    }
    // the picked team's manager ticked under Controllers (§4.5a New session **Team**). `applyRole` calls
    // it too, since the roles a Team pick reloads re-tick the role's controllers after the pick
    // (TD-296 #8: the async `loadRoles` cleared the tick `applyTeam` had just set)
    function tickTeamManager() {
      const o = teamSel && teamSel.selectedOptions[0];
      if (o && o.value && o.dataset.manager) for (const c of picker.querySelectorAll("[name=controller]")) if (c.value === o.dataset.manager) c.checked = true;
    }
    function applyTeam() {
      if (!teamSel) return;
      const o = teamSel.selectedOptions[0];
      if (o && o.value) {
        let dirs = [];
        try { dirs = JSON.parse(o.dataset.dirs || "[]"); } catch (e) { dirs = []; }
        options(dirs); narrowRepos();
        if (!dirs.includes(dir.value.trim()) && dirs.length) { dir.value = dirs[0]; syncRepo(); check(); loadRoles(); nameCheck(); }
        tickTeamManager();
        // the team's host is the Host pick's (§4.5a New session **the form**), when it is one to pick
        if (hostSel && o.dataset.host && [...hostSel.options].some((x) => x.value === o.dataset.host && !x.disabled)) {
          if (hostSel.value !== o.dataset.host) { hostSel.value = o.dataset.host; gate(); loadRepos(); }
        }
        // a role a member line names starts a member (TD-1167); any other a person's own session in the team (§4.9)
        underMe = !memberLines().length; applyMode();
      } else { underMe = false; options(allDirs); narrowRepos(); applyMode(); }  // *none*: a role is presumed unattended again
      applyLogin();  // the team's login, on the host the pick set
      teamRoles();
      teamLine();
    }
    if (teamSel) { teamSel.addEventListener("change", applyTeam); dir.addEventListener("change", teamLine); }

    applyShell();  // a Resume with changes… of a shell lands with the shell picked
    applyRepo(false);  // the page drew the pick; the typed path is checked once if it is the one
    loadWorktrees();
    check();  // both once at load: a prefilled directory and a prefilled name are checked too
    nameCheck();
    applyRole();  // the ticks the page rendered are the repo's; a role picked later may narrow them
    if (teamSel && teamSel.value) applyTeam();  // a prefilled team (a Resume of a team's session)
  };

  // ---- Focus ----
  // The side panel's remembered folds (§4.5 *The Focus screen's anatomy*, TD-964): read under
  // `focus.fold.<card>`, a new key, so a browser that remembered a newly folded card open
  // (Reports, Inbox, Sent, Ready to close) starts from the new default; the cards whose default did
  // not change fall back to what the browser chose under the old `focus.side.<card>`.
  AO.sideFoldKey = (card) => `focus.fold.${card}`;
  AO.sideFoldKept = (card) => !["reports", "inbox", "sent", "ready"].includes(card);
  // the Inbox card's summary (TD-964): *n unread of m* in the rail's blue, *m, all read* in grey
  AO.inboxSummary = function (unread, total) {
    if (!total) return "";
    return unread ? `<span class="badge unread">${unread} unread of ${total}</span>` : `${total}, all read`;
  };
  // the Sent card's summary (§4.5a *Focus side panel: Sent*, TD-1409): *n sent*, and *, m waiting* in
  // amber while an ask or steer of its is open — the record's counts of what the outbox keeps
  AO.sentSummary = function (sent, waiting) {
    if (!sent) return "";
    return waiting ? `${sent} sent<span class="waiting">, ${waiting} waiting</span>` : `${sent} sent`;
  };
  // what became of a sent question, in the home's words (§4.10 *One place decides open, and one gives a closed
  // question's words*, TD-3436): *waiting* while nothing has closed it
  AO.sentState = function (e) {
    if (e.kind !== "ask" && e.kind !== "steer") return "";
    return e.closed_words || "waiting";
  };
  // One entry of the Sent card: its recipients (ids on hover), kind, subject, `about` and age, the
  // body folded as an Inbox entry's is, and a question's state. Display only: no Reply, no Delete.
  AO.sentEntry = function (e) {
    const st = AO.sentState(e);
    const to = (e.to_names || e.to || []).join(", ");
    return `<div class="mail sent" data-msg="${esc(e.id)}">`
      + `<div class="row gap"><span class="ref" title="to ${esc((e.to || []).join(", "))}">to ${esc(to)}</span>`
      + `<span class="st kind">${esc(e.kind)}</span>${e.about ? `<span class="st">re ${esc(e.about)}</span>` : ""}`
      + `<span class="grow"></span><span class="st age" data-since="${esc(e.at || "")}">${fmtAge(e.at)}</span></div>`
      + (e.subject ? `<div class="st subj">${esc(e.subject)}</div>` : "")
      + AO.foldBody(e)
      + (e.waits && !e.closed_reason ? `<div class="st dflt routed">${esc(e.waits)}</div>` : "")
      + (st ? `<div class="row gap"><span class="st${st === "waiting" ? " waiting" : ""}">${esc(st)}</span></div>` : "")
      + `</div>`;
  };
  // the Ready to close card's summary (TD-964): ✓ once every check passes, else the first failing
  // check and *+n* for the rest, in amber; the hover names every failing check
  AO.readySummary = function (checks) {
    const bad = (checks || []).filter(([, ok]) => !ok).map(([n]) => n);
    if (!(checks || []).length) return { text: "", title: "", warn: false };
    if (!bad.length) return { text: "✓", title: "every check passes", warn: false };
    return {
      text: `✗ ${bad[0]}${bad.length > 1 ? `, +${bad.length - 1}` : ""}`,
      title: bad.map((n) => `✗ ${n}`).join(" · "),
      warn: true,
    };
  };
  // The rail's glyphs (§4.5 *The panel put away*, TD-412): one per side card that has something to
  // say, in the panel's order — `card` is the `data-side` a press opens ("" for needs-you, whose
  // prompt is the identity line's, never the panel's), `title` the card's heading and its line.
  AO.railGlyphs = function (v, ready, inboxN, lines, editor) {
    const g = [], ln = lines || {};
    if (v.state === "needs-you") g.push({ card: "", text: "!", title: "Needs you — the prompt is on the identity line" });
    if (v.doing && v.doing.text) g.push({ card: "working", text: "✎", title: `Working — ${v.doing.text}` });
    const reports = (v.progress || []).length + (v.findings || []).length;
    if (reports) g.push({ card: "reports", text: String(reports), title: `Reports — ${ln.reports || reports}` });
    if (inboxN) g.push({ card: "inbox", text: String(inboxN), title: `Inbox — ${ln.inbox || inboxN}` });
    if (ready) g.push({ card: "ready", text: "✓", title: "Ready to close — every check passes" });
    // last, the editor button whenever the Session card draws it (TD-525): its press opens the
    // worktree as the button does, so it carries the button's `href` and brings no card back
    if (editor && editor.url) g.push({ card: "editor", text: "‹›", title: `${editor.label} — opens the worktree`, href: editor.url, label: editor.label });
    return g;
  };
  // …drawn: a button that opens its card, or for **‹›** the editor's link, opened by the `a.editor`
  // handler as the Session card's button is (TD-525)
  AO.railHtml = function (v, ready, inboxN, lines, editor) {
    return AO.railGlyphs(v, ready, inboxN, lines, editor)
      .map((x) => x.href
        ? `<a class="railbtn editor g-${x.card}" href="${esc(x.href)}" data-label="${esc(x.label)}" title="${esc(x.title)}">${esc(x.text)}</a>`
        : `<button class="railbtn g-${x.card || "needs"}" type="button" data-rail="${x.card}" title="${esc(x.title)}">${esc(x.text)}</button>`)
      .join("");
  };
  // **» put away** / **«** and the glyphs (§4.5a, TD-412): `side` gains `rail` and the choice is
  // remembered per browser as `focus.side`, the key the template's inline script reads before the
  // first paint; a glyph brings the panel back with its card open — `card(name)` finds the fold,
  // and opening it writes the fold's key as a click would.
  AO.wireRail = function ({ side, away, back, glyphs, card }) {
    const putAway = (on) => { side.classList.toggle("rail", on); store.set("focus.side", on ? "away" : null); };
    away.addEventListener("click", () => putAway(true));
    back.addEventListener("click", () => putAway(false));
    glyphs.addEventListener("click", (e) => {
      const b = e.target.closest("[data-rail]"); if (!b) return;
      putAway(false);
      const d = b.dataset.rail ? card(b.dataset.rail) : null;
      if (d) { d.open = true; d.scrollIntoView({ block: "nearest" }); }
    });
  };
  // **a URL is a link** (§4.6 *A URL in the pane is a link*, §4.5a, TD-422): the web-links addon
  // calls this on any click of a URL it underlined, so the modifier is the gate — a plain click
  // falls through to the selection — and only http and https open, whatever the addon's regex took.
  AO.paneLink = function (event, uri, open) {
    if (!(event && (event.ctrlKey || event.metaKey))) return false;
    let scheme;
    try { scheme = new URL(uri).protocol; } catch (e) { return false; }
    if (scheme !== "http:" && scheme !== "https:") return false;
    (open || window.open)(uri, "_blank", "noopener");
    return true;
  };
  // **a hyperlink is a link** (§4.6 *A hyperlink in the pane is a link*, §4.5a, TD-847): xterm's
  // OSC 8 provider hands a label's hidden target here, the bridge's attach having asked tmux for
  // `hyperlinks`. `activate` wraps `AO.paneLink`, which would take xterm's third argument (the
  // range) as its `open`; hover shows the target, since the label does not. The provider itself
  // drops any target that is not http or https (`allowNonHttpProtocols` stays unset), and
  // `AO.paneLink` checks again.
  // On a phone (TD-1299) its `hover` also records the link for the held press (`AO.linkPress`), and `leave` clears it.
  AO.paneLinkHandler = function (el, rec) {
    return {
      activate: (e, uri) => AO.paneLink(e, uri),
      hover: (e, uri) => { el.title = uri; if (rec) rec.record({ uri, open: (ev) => AO.paneLink(ev, uri) }); },
      leave: (e, uri) => { el.title = ""; if (rec) rec.clear({ uri }); },
    };
  };
  // The web-links addon's options (TD-1299): the same recorder, its open the addon's own handler
  AO.webLinkOptions = (rec) => ({
    hover: (e, uri) => rec.record({ uri, open: (ev) => AO.paneLink(ev, uri) }),
    leave: (e, uri) => rec.clear({ uri }),
  });
  // **a path is a link** (§4.6 *A path in the pane is a link*, §4.5a, TD-501): the runs one row of
  // the pane names that could be a file — a run with a `/` in it, relative, `./`, `~/` or absolute,
  // with an optional `:line` or `:line:col`, the bracket or sentence stop at its tail cut off; a run
  // inside a URL is the URL's. A segment takes any letter, mark or digit and `_.@+-`; one after the
  // first `/` takes `#`, `,` and `=` too, so `--file=src/a.py` is still `src/a.py` (TD-1262). A run
  // holding one of those is followed by its pieces without them (`a/b.py,c/d.py`, `src/a.py#L12`), in
  // order of start, so the first the host resolves is the link. Each is `{run, path, line, col, start,
  // end}`, `start`/`end` the run's columns in the row's text (end exclusive). The shape only asks: the
  // host says which are files.
  // **A brace set** (§4.6, TD-1959, TD-1989): a run may hold one `{a,b,…}` after its first `/` — two to eight
  // choices, each a non-empty run of the segment characters without `/`, `,`, `{` or `}` — and is given as its
  // expansions in the set's order, each its own entry with the run's `start`, `end` and `run` and its own `path`,
  // marked `expansion` (`choice` its place in the set), the literal run never; the set's `,` is no piece separator,
  // and a `#`, `,` or `=` outside it makes pieces as above, each expanded. The tail strip spares the set's own `}`.
  // A second set, a nested one, a set before the first `/` or a stray brace cuts the run at its first brace, the part
  // before it, its trailing `/` dropped, a candidate where it holds a `/`.
  AO.pathRuns = function (text) {
    const urls = [];
    for (const m of String(text).matchAll(/[A-Za-z][A-Za-z0-9+.-]*:\/\/\S+/g)) urls.push([m.index, m.index + m[0].length]);
    const seg = "[\\p{L}\\p{M}\\p{N}_.@+-]";
    const wide = new RegExp(`(?:~|\\.{1,2})?\\/?${seg}+(?:\\/[\\p{L}\\p{M}\\p{N}_.@+#,={}-]+)+(?::\\d+(?::\\d+)?)?`, "gu");
    const narrow = new RegExp(`(?:~|\\.{1,2})?\\/?${seg}+(?:\\/${seg}+)+(?::\\d+(?::\\d+)?)?`, "gu");
    const choice = /^[\p{L}\p{M}\p{N}_.@+#=-]+$/u;
    const strip = (p) => p.replace(/[.,;:)\]}'"]+$/, "");
    // a path's one valid set (`set`: [open, close, choices]) with what follows it stripped where the run has no
    // `:line` tail; or the path cut at its first brace (`cut`); or, with no brace, the path stripped as ever
    const braces = (path, tail) => {
      const open = path.search(/[{}]/);
      if (open < 0) return { path: tail ? path : strip(path) };
      const close = path.indexOf("}", open + 1);
      const cut = { path: strip(path.slice(0, open).replace(/\/+$/, "")), cut: true };  // as main read `a/b/{c`: `a/b`
      if (path[open] !== "{" || close < 0 || open < path.indexOf("/")) return cut;
      const body = path.slice(open + 1, close).split(",");
      const after = tail ? path.slice(close + 1) : strip(path.slice(close + 1));
      if (body.length < 2 || body.length > 8 || !body.every((c) => choice.test(c)) || /[{}]/.test(after)) return cut;
      return { path: path.slice(0, close + 1) + after, set: [open, close, body] };
    };
    const expand = (r, set) => set[2].map((c, k) => ({ ...r,
      path: r.path.slice(0, set[0]) + c + r.path.slice(set[1] + 1), expansion: true, choice: k }));
    const scan = (s, re, base) => {
      const got = [];
      for (const m of s.matchAll(re)) {
        const start = base + m.index;
        if (urls.some(([a, b]) => start < b && start + m[0].length > a)) continue;
        const lc = m[0].match(/:(\d+)(?::(\d+))?$/);
        const b = braces(lc ? m[0].slice(0, lc.index) : m[0], !!lc);
        const path = b.path, tail = lc && !b.cut, run = tail ? m[0] : path;
        if (!path.includes("/") || /^\.*\/*$/.test(path) || path.length > 512) continue;  // the read's bound
        got.push({ run, path, line: tail ? +lc[1] : null, col: tail && lc[2] ? +lc[2] : null, start,
          end: start + run.length, set: b.set || null });
      }
      return got;
    };
    const out = [];
    const MASK = "\uA66E";  // a letter no path names: the set's columns while its run is cut into pieces
    for (const r of scan(String(text), wide, 0)) {
      const { set, ...whole } = r;
      out.push(...(set ? expand(whole, set) : [whole]));
      const at = set ? set[0] : -1, masked = set ? whole.run.slice(0, at) + MASK.repeat(set[1] + 1 - at)
        + whole.run.slice(set[1] + 1) : whole.run;
      if (!/[#,=]/.test(masked)) continue;
      for (const { set: _none, ...p } of scan(masked, narrow, whole.start)) {
        if (p.run === masked) continue;
        const from = p.start - whole.start, run = whole.run.slice(from, from + p.run.length);
        const piece = { ...p, run, path: whole.run.slice(from, from + p.path.length), piece: true };
        const lo = at - from, hi = set ? set[1] - from : -1;
        out.push(...(set && lo >= 0 && hi < p.path.length ? expand(piece, [lo, hi, set[2]]) : [piece]));
      }
    }
    return out;
  };
  // …and the press, `AO.paneLink`'s shape: no modifier, nothing; else the editor's file form filled
  // with the host's resolved path, percent-encoded with `/` kept (§5, TD-011), and handed to the
  // protocol handler after the session's folder (`AO.openFile`, TD-535). On every `vscode` form — a `vscode://` URL that
  // ends at `{path}`: local, ssh-remote, container — the line rides after the path, `:line[:col]` as
  // printed and `:1` where none was, since VS Code opens a remote path as a file only when it ends in
  // `:digits` (TD-524, TD-526); a template's `{line}` takes the line (`1` where none was) and a
  // template without it is filled as it stands.
  AO.fileUrl = function (file, resolved, line, col) {
    const path = String(resolved).split("/").map(encodeURIComponent).join("/");
    const vscode = file.startsWith("vscode://") && file.endsWith("{path}");
    const at = vscode ? `:${line || 1}${line && col ? `:${col}` : ""}` : "";
    return file.replace("{path}", path + at).replaceAll("{line}", String(line || 1));
  };
  // **Which folder goes first** for a resolved path (§4.6 *The press is two launches*, §4.2 *The record's `cwd`*,
  // TD-1988): the record's `cwd_root` where it holds the path and is the deeper of it and `dir`'s top level
  // (`git.top`, else `dir`) that does — a worktree nested under the main checkout lies under both, and the inner
  // wins — the server's `common.under_cwd_root`, compared as strings since the host wrote both as real paths
  AO.underCwdRoot = function (path, root, top) {
    const holds = (t) => !!t && (path === t || path.startsWith(String(t).replace(/\/+$/, "") + "/"));
    if (!root || !path || !holds(root)) return false;
    return !holds(top) || String(root).length > String(top).length;
  };
  // …the editor a press of `resolved` opens by: the view's `editor.cwd_url` in place of the Session card's folder
  // link where the path lies under `cwd_root` by that rule, and the editor as it is otherwise
  AO.pressEditor = function (editor, resolved) {
    if (!editor || !editor.cwd_url || !AO.underCwdRoot(String(resolved || ""), editor.cwd_root, editor.top)) return editor;
    return { ...editor, url: editor.cwd_url };
  };
  // …the Focus page's editor object, which the pane's provider holds, given the record's `cwd`, `cwd_root` and the
  // top level (`git.top`, else `dir`) beside the view's `cwd_url`, so the provider's cache keys on `cwd` and a
  // press picks its folder by `AO.pressEditor`; true when `cwd` changed, so the page drops the provider's cache
  AO.focusCwd = function (ed, v) {
    if (!ed || !v) return false;
    const was = ed.cwd || "";
    Object.assign(ed, {
      cwd: v.cwd || "", cwd_root: v.cwd_root || "", top: (v.git && v.git.top) || v.dir || "",
      cwd_url: (v.editor && v.editor.cwd_url) || null,
    });
    return was !== ed.cwd;
  };
  AO.pathLink = function (event, editor, resolved, line, col, open) {
    const file = editor && editor.file;
    if (!(event && (event.ctrlKey || event.metaKey)) || !file || !resolved) return false;
    AO.openFile(AO.pressEditor(editor, resolved), AO.fileUrl(file, resolved, line, col), open);
    return true;
  };
  // **A path in a transcript is a link too** (§4.6, §4.5a *Transcript*, TD-691): the pane's shape
  // (`AO.pathRuns`) over a turn's text, a tool line's input and a tool result's text, the same `paths`
  // read, the same press. The asker keeps one ask in flight and each run's answer for the page's life,
  // eight runs at most per ask, so a path met twice is asked once; a failed ask, or a run the answer
  // leaves out, keeps nothing.
  AO.TRANSCRIPT_TEXT = ".ttext, .targ, .tbody";
  // §4.5a *Focus side panel, Git card: working in* (TD-1959, built by TD-1988): the line under the summary where the
  // record has `cwd_root` — the path whole on hover and cut from its left by the stylesheet, a link to the view's
  // `editor.cwd_url` (the editor button's folder form, so it carries the button's label for its toast), text where
  // the view serves none; hidden without `cwd_root`
  AO.paintWorkingIn = function (el, v) {
    const root = (v && v.cwd_root) || "";
    el.classList.toggle("hidden", !root);
    const span = el.querySelector(".gitcwdpath");
    if (!span) return;
    span.title = root;
    span.textContent = "";
    const bdi = document.createElement("bdi");
    bdi.textContent = root;
    const url = v.editor && v.editor.cwd_url;
    if (url) {
      const a = document.createElement("a");
      a.className = "link editor"; a.id = "gitcwdlink"; a.href = url; a.dataset.label = v.editor.label || "";
      a.appendChild(bdi); span.appendChild(a);
    } else span.appendChild(bdi);
  };

  AO.pathsAsker = function (ask) {
    const known = new Map();
    let chain = Promise.resolve();
    const run = (paths) => {
      const want = [...new Set(paths)].filter((p) => !known.has(p));
      let step = Promise.resolve();
      for (let i = 0; i < want.length; i += 8) {
        const batch = want.slice(i, i + 8);
        step = step.then(() => ask(batch)).then((got) => {
          const ans = (got && got.paths) || {};
          batch.forEach((p) => { if (p in ans) known.set(p, ans[p] || null); });  // a run left out is asked again
        });
      }
      return step.catch(() => {}).then(() => Object.fromEntries(paths.filter((p) => known.get(p)).map((p) => [p, known.get(p)])));
    };
    return {
      resolve(paths) { const p = chain.then(() => run(paths)); chain = p; return p; },
      // what is known already, asking nothing: a row a poll redrew is relinked from it (TD-1108)
      cached(paths) { return Object.fromEntries(paths.filter((p) => known.get(p)).map((p) => [p, known.get(p)])); },
    };
  };
  // …a text with each resolved run an `a.editor` the click handler opens on Ctrl or Cmd alone
  // (`data-ctrl`), the session's folder first as the recent files' links, the rest escaped text
  // (the moved folder's link, `cwd_url`, for a path under the record's `cwd_root`: `AO.pressEditor`, TD-1988)
  AO.pathLinksHtml = function (text, paths, editor) {
    const s = String(text), label = editor.label || "the editor";
    const wait = typeof editor.wait === "number" ? ` data-wait="${editor.wait}"` : "";
    let out = "", at = 0;
    for (const r of AO.pathRuns(s)) {
      const to = paths[r.path];
      if (!to || r.start < at) continue;
      const url = AO.pressEditor(editor, to).url;
      const folder = url ? ` data-folder="${esc(url)}"${wait}` : "";
      out += esc(s.slice(at, r.start)) + `<a class="editor tpath" data-ctrl href="${esc(AO.fileUrl(editor.file, to, r.line, r.col))}"${folder}`
        + ` data-label="${esc(label)}" title="${esc(`Ctrl+click: ${to} in ${label}`)}">${esc(r.run)}</a>`;
      at = r.end;
    }
    return out + esc(s.slice(at));
  };
  // …a turn block, on its first hover: asked once, whatever the answer; the texts holding a resolved run redrawn
  AO.transcriptBlock = function (block, asker, editor) {
    if (!block || block.dataset.paths) return null;
    block.dataset.paths = "asked";
    const els = [...block.querySelectorAll(AO.TRANSCRIPT_TEXT)];
    const runs = els.map((el) => AO.pathRuns(el.textContent));
    const paths = [...new Set(runs.flat().map((r) => r.path))];
    if (!paths.length) return null;
    return asker.resolve(paths).then((got) => {
      els.forEach((el, i) => { if (runs[i].some((r) => got[r.path])) el.innerHTML = AO.pathLinksHtml(el.textContent, got, editor); });
    });
  };
  // **A path in the Inbox and the Queue is a link too** (§4.6, §4.5a, TD-1108): the texts `AO.ITEM_TEXT` names
  // in a row the server gave a context (`data-paths-ctx`: `id:<record>`, `repo:<root>` or `home`), asked of
  // `POST /api/paths` on the row's first hover by one asker per context and `cwd` pair, kept for the page's life.
  // One the route refused, or whose first answer has no file form, goes quiet: every later batch answers `null`
  // with no fetch. The answer's `file`, `label` and `wait` are kept from the first answer. An `id:` row carries the
  // record's `cwd` as it was rendered (`data-paths-cwd`, TD-1988), and it keys the asker, its `meta` with it,
  // so a session that moved has each run asked again; the `ctx` sent is unchanged.
  AO.ITEM_TEXT = ".body, .boardreply";
  // a row, and a card page panel its context is moved to (*About the question*, TD-3495)
  AO.PATH_ROWS = ".mailrow[data-paths-ctx], .qpctx[data-paths-ctx]";
  const itemAskers = new Map();
  const itemKey = (ctx, cwd) => `${ctx}\n${cwd || ""}`;
  AO.itemAsker = function (ctx, cwd) {
    const key = itemKey(ctx, cwd);
    if (itemAskers.has(key)) return itemAskers.get(key);
    const meta = { file: null, label: "", wait: undefined, answered: false, quiet: false };
    const asker = AO.pathsAsker(async (runs) => {
      if (meta.quiet) return { paths: Object.fromEntries(runs.map((r) => [r, null])) };
      const r = await fetch("/api/paths", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ runs, ctx }),
      });
      if (!r.ok) throw new Error(String(r.status));  // nothing cached: the next hover of a new row asks again
      const got = await r.json();
      if (!meta.answered) {
        meta.answered = true;
        Object.assign(meta, { file: got.file || null, label: got.label || "", wait: got.wait });
        if (!got.file) meta.quiet = true;
      }
      if (got.refused) meta.quiet = true;
      return got;
    });
    const one = { asker, meta };
    itemAskers.set(key, one);
    return one;
  };
  // …each answered run in an element's text nodes an `a.editor` the click handler opens on Ctrl or Cmd,
  // the node split around it, so `<code>`, `<b>` and links stay; nothing under an `a`, a `button` or a
  // `summary` (a Read line's plain click opens its item), and nothing redrawn from `textContent`
  AO.linkItemText = function (el, got, meta) {
    if (!el || !meta.file || (el.closest && el.closest("a, button, summary"))) return;
    const doc = el.ownerDocument || document, label = meta.label || "the editor";
    const split = (t) => {
      const s = String(t.nodeValue), parent = t.parentNode;
      let at = 0;
      for (const r of AO.pathRuns(s)) {
        const to = got[r.path];
        if (!to || r.start < at) continue;
        if (r.start > at) parent.insertBefore(doc.createTextNode(s.slice(at, r.start)), t);
        const a = doc.createElement("a");
        a.className = "editor tpath";
        a.setAttribute("data-ctrl", "");
        a.setAttribute("href", AO.fileUrl(meta.file, to.path, r.line, r.col));
        a.setAttribute("data-label", label);
        a.setAttribute("title", `Ctrl+click: ${to.path} in ${label}`);
        if (to.folder) {
          a.setAttribute("data-folder", to.folder);
          if (typeof meta.wait === "number") a.setAttribute("data-wait", String(meta.wait));
        }
        a.textContent = r.run;
        parent.insertBefore(a, t);
        at = r.end;
      }
      if (!at) return;
      if (at < s.length) parent.insertBefore(doc.createTextNode(s.slice(at)), t);
      parent.removeChild(t);
    };
    const walk = (n) => Array.from(n.childNodes || []).forEach((c) => {
      if (c.nodeType === 3) split(c);
      else if (c.nodeType === 1 && !/^(A|BUTTON|SUMMARY)$/i.test(c.nodeName)) walk(c);
    });
    walk(el);
  };
  // …the texts under `box` (a row, or a fold's body inside one), their runs asked — or, `cacheOnly`, read
  // from what the row's context already knows — and linked
  AO.linkItem = function (row, box, cacheOnly) {
    const ctx = row && row.dataset && row.dataset.pathsCtx, cwd = (row && row.dataset && row.dataset.pathsCwd) || "";
    if (!ctx || (cacheOnly && !itemAskers.has(itemKey(ctx, cwd)))) return null;
    const els = [...(box || row).querySelectorAll(AO.ITEM_TEXT)];
    const paths = [...new Set(els.flatMap((el) => AO.pathRuns(el.textContent).map((r) => r.path)))];
    if (!paths.length) return null;
    const { asker, meta } = AO.itemAsker(ctx, cwd);
    const link = (got) => els.forEach((el) => AO.linkItemText(el, got, meta));
    if (cacheOnly) { link(asker.cached(paths)); return null; }
    return asker.resolve(paths).then(link);
  };
  // …a row's first hover asks, once, whatever the answer
  AO.askItem = function (row) {
    if (!row || !row.dataset || row.dataset.pathsAsked) return null;
    row.dataset.pathsAsked = "1";
    return AO.linkItem(row, row, false);
  };
  document.addEventListener?.("mouseover", (ev) => {
    const row = ev.target && ev.target.closest && ev.target.closest(AO.PATH_ROWS);
    if (row) AO.askItem(row);
  });
  // The Session card's **recent files** (§4.5 item 4, §4.5a, TD-525): the record's `files`, newest
  // first, each drawn relative to the session's directory (else its repo) with the absolute path and
  // its time on hover — the file's, or the commit's and its short sha (TD-538) — **M** before one
  // `git.files` holds (its porcelain lines, relative to the worktree), and a link by the editor's file
  // form at line 1 — the `a.editor` handler opens it on a
  // plain click, after the session's folder unless the person turned that off (`editor.first`, TD-536).
  // No file form, no links: the paths are text. "" when the work has changed nothing.
  AO.recentFiles = function (v, editor) {
    const files = v.files || [];
    if (!files.length) return "";
    const under = (p, root) => (root && p.startsWith(root.replace(/\/+$/, "") + "/") ? p.slice(root.replace(/\/+$/, "").length + 1) : null);
    // a porcelain path is relative to the worktree's root, which is the directory or above it
    const changed = ((v.git && v.git.files) || []).map((f) => String(f).slice(String(f).indexOf(" ") + 1));
    const dir = String(v.dir || "").replace(/\/+$/, "") + "/";
    const isChanged = (p) => changed.some((c) => p.endsWith("/" + c) && dir.startsWith(p.slice(0, p.length - c.length)));
    const file = editor && editor.file;
    const folder = editor && editor.url && editor.first !== false
      ? ` data-folder="${esc(editor.url)}"${typeof editor.wait === "number" ? ` data-wait="${editor.wait}"` : ""}` : "";
    return files.map((f) => {
      const p = String(f.path || ""), rel = under(p, v.dir) ?? under(p, v.repo) ?? p;
      const mark = v.dir && isChanged(p) ? '<span class="fmark" title="changed in the worktree">M</span> ' : "";
      // the time the file's own for one uncommitted, the commit's and its short sha for one committed (§4.5a)
      const when = f.at ? `${String(f.at).slice(0, 16).replace("T", " ")}Z` : "";
      const title = esc(`${p}${f.sha ? ` — committed ${String(f.sha).slice(0, 7)} ${when}` : when ? ` — edited ${when}` : ""}`);
      const name = file
        ? `<a class="editor" href="${esc(AO.fileUrl(file, p, 1))}"${folder} data-label="${esc(editor.label || "the editor")}" title="${title}">${esc(rel)}</a>`
        : `<span title="${title}">${esc(rel)}</span>`;
      return `<div>${mark}${name}</div>`;
    }).join("");
  };
  // The Git card's **changed files** (§4.5a *Focus side panel, Git card: changed files*, TD-627, built
  // by TD-628): `git.files`' lines in their order, the status code as text and the path a link by the
  // recent files' form — the porcelain path joined to the worktree's top level (`root`, which the page
  // was served; the directory where it was not), no line. A deletion (a code ending in `D`) and a new
  // directory (`dir/`) stay text, with why on hover; no file form, every line text. "clean" for none.
  AO.gitFiles = function (v, editor, root) {
    const lines = (v.git && v.git.files) || [];
    if (!lines.length) return '<div class="muted">clean</div>';
    const file = editor && editor.file;
    const folder = editor && editor.url && editor.first !== false
      ? ` data-folder="${esc(editor.url)}"${typeof editor.wait === "number" ? ` data-wait="${editor.wait}"` : ""}` : "";
    const top = String(root || v.dir || "").replace(/\/+$/, "");
    return lines.map((f) => {
      const line = String(f), at = line.indexOf(" ");
      const code = at < 0 ? "" : line.slice(0, at), p = at < 0 ? line : line.slice(at + 1);
      const why = code.endsWith("D") ? "deleted in the worktree"
        : p.endsWith("/") ? "a new directory: open it from the worktree's window" : "";
      if (!file || !top || why) return `<div>${esc(code)} <span${why && file ? ` title="${esc(why)}"` : ""}>${esc(p)}</span></div>`;
      const full = `${top}/${p}`;
      return `<div>${esc(code)} <a class="editor" href="${esc(AO.fileUrl(file, full))}"${folder} data-label="${esc(editor.label || "the editor")}" title="${esc(full)}">${esc(p)}</a></div>`;
    }).join("");
  };
  // The Git card's **pick** (§4.5a *Focus side panel, Git card: the pick · ↑ · ↓*, §4.2 *The Git card's
  // pick*, TD-856, built by TD-862): the select's entries in order — `tree`, the ten commits' shas, `session`
  // — and its options, each commit *HEAD · 1a2b3c4 · subject* cut at forty, whole on hover.
  AO.gitPickEntries = (commits) => ["tree", ...(commits || []).map((c) => c.sha), "session"];
  AO.gitPickOptions = function (commits, pick) {
    const opt = (value, text, title) =>
      `<option value="${esc(value)}"${value === pick ? " selected" : ""}${title ? ` title="${esc(title)}"` : ""}>${esc(text)}</option>`;
    return opt("tree", "Working tree") + (commits || []).map((c) => {
      const subject = String(c.subject || ""), cut = subject.length > 40 ? `${subject.slice(0, 40)}…` : subject;
      return opt(c.sha, `${c.ref} · ${String(c.sha).slice(0, 7)} · ${cut}`, subject);
    }).join("") + opt("session", "Session");
  };
  // A held pick after the commits were read again: a sha still among the ten keeps its lines (relabelled by
  // the options), one gone — a rebase, an amend, ten commits more — goes back to Working tree.
  AO.gitPickHeld = (commits, pick) => (AO.gitPickEntries(commits).includes(pick) ? pick : "tree");
  // ↑ newer, ↓ older, each stopping at its end: what is listed steps, never a line in the list.
  AO.gitPickStep = function (commits, pick, by) {
    const all = AO.gitPickEntries(commits), at = Math.max(0, all.indexOf(pick));
    return all[Math.min(all.length - 1, Math.max(0, at + by))];
  };
  // A commit's naming line: short sha, subject and age, the full subject and the author on hover.
  AO.gitPickNaming = function (c) {
    if (!c) return "";
    const title = `${c.subject || ""}${c.author ? ` — ${c.author}` : ""}`;
    return `<span title="${esc(title)}">${esc(String(c.sha).slice(0, 7))} · ${esc(c.subject || "")}${c.at ? ` · ${esc(fmtAge(c.at))} ago` : ""}</span>`;
  };
  // A commit's or Session's lines, `{code, path, gone}` from the read: git's letter and the path, a link by
  // *changed files*' form where that row draws one; text where there is nothing to open — a `D` and a path
  // the read marks `gone` — with why on hover; Session's *n more* past the hundred.
  AO.gitPickLines = function (answer, pick, editor, root) {
    const files = (answer && answer.files) || [];
    const more = pick === "session" && answer && answer.more ? `<div class="muted">${answer.more} more</div>` : "";
    if (!files.length) return (more || '<div class="muted">nothing</div>');
    const file = editor && editor.file;
    const folder = editor && editor.url && editor.first !== false
      ? ` data-folder="${esc(editor.url)}"${typeof editor.wait === "number" ? ` data-wait="${editor.wait}"` : ""}` : "";
    const top = String(root || "").replace(/\/+$/, "");
    return files.map((f) => {
      const code = String(f.code || ""), p = String(f.path || "");
      const why = code === "D" ? (pick === "session" ? "deleted since the base" : "deleted by this commit")
        : f.gone ? "not in the worktree now" : "";
      if (!file || !top || why) return `<div>${esc(code)} <span${why ? ` title="${esc(why)}"` : ""}>${esc(p)}</span></div>`;
      const full = `${top}/${p}`;
      return `<div>${esc(code)} <a class="editor" href="${esc(AO.fileUrl(file, full))}"${folder} data-label="${esc(editor.label || "the editor")}" title="${esc(full)}">${esc(p)}</a></div>`;
    }).join("") + more;
  };
  // The card's glue: the commits read on load and again when `git.oid` moves; a commit's lines on its pick;
  // Session's on its pick and again when the oid or the porcelain changes; Working tree drawn from the
  // record as *changed files* is. A failed read keeps the pick and says so in place of the lines. Nothing
  // is kept across a load. `read(pick)` answers the route's JSON or rejects with why.
  AO.gitPick = function (els, read) {
    const st = { commits: [], pick: "tree", answer: null, oid: null, porcelain: null, v: null, editor: null, root: "", asked: 0,
      options: null };
    const paint = () => {
      const { sel, up, down, line, files } = els;
      const options = AO.gitPickOptions(st.commits, st.pick);
      if (options !== st.options) { sel.innerHTML = options; st.options = options; }  // an open select stays open
      sel.value = st.pick;
      const all = AO.gitPickEntries(st.commits), at = all.indexOf(st.pick);
      up.disabled = at <= 0; down.disabled = at >= all.length - 1;
      const commit = st.commits.find((c) => c.sha === st.pick);
      line.innerHTML = commit ? AO.gitPickNaming(commit) : "";
      line.classList.toggle("hidden", !commit);
      if (st.pick === "tree") { if (st.v) files.innerHTML = AO.gitFiles(st.v, st.editor, st.root); return; }
      if (st.answer && st.answer.error) files.innerHTML = `<div class="muted">could not read: ${esc(st.answer.error)}</div>`;
      else if (st.answer) files.innerHTML = AO.gitPickLines(st.answer, st.pick, st.editor, st.root);
    };
    const ask = (pick) => {
      const n = ++st.asked;
      return read(pick).then((a) => {
        if (n !== st.asked) return;  // a later pick's answer is the one drawn
        st.commits = a.commits || [];
        st.pick = AO.gitPickHeld(st.commits, st.pick);
        if (st.pick === pick && pick !== "tree") st.answer = a;
        paint();
      }, (why) => {
        if (n !== st.asked) return;
        const error = String((why && why.message) || why).replace(/^git_files: /, "");
        // a held sha the host no longer counts among the ten: back to Working tree, the commits read again
        if (pick !== "tree" && pick !== "session" && /not among the last ten commits/.test(error)) {
          st.pick = "tree"; st.answer = null; paint();
          return ask("tree");
        }
        if (pick !== "tree") st.answer = { error };
        paint();
      });
    };
    const choose = (pick) => {
      if (pick === st.pick) return;
      st.pick = pick; st.answer = null;
      if (pick !== "tree") els.files.innerHTML = '<div class="muted">reading…</div>';
      paint();
      ask(pick);
    };
    els.sel.addEventListener("change", () => choose(els.sel.value));
    els.up.addEventListener("click", () => choose(AO.gitPickStep(st.commits, st.pick, -1)));
    els.down.addEventListener("click", () => choose(AO.gitPickStep(st.commits, st.pick, 1)));
    return {
      state: st,
      update(v, editor, root) {
        st.v = v; st.editor = editor; st.root = root;
        const oid = (v.git && v.git.oid) || "", porcelain = JSON.stringify((v.git && v.git.files) || []);
        const moved = st.oid !== null && oid !== st.oid, first = st.oid === null;
        const changed = st.porcelain !== null && porcelain !== st.porcelain;
        st.oid = oid; st.porcelain = porcelain;
        paint();
        if (first || moved) ask(st.pick);
        else if (st.pick === "session" && changed) ask("session");
      },
    };
  };
  // …painted into the Session card's row and its term from the view and each delta: shown with
  // the work's first change, hidden while it has none
  AO.paintRecent = function (v, editor, row, dt) {
    const rf = AO.recentFiles(v, editor);
    row.innerHTML = rf;
    row.classList.toggle("hidden", !rf); dt.classList.toggle("hidden", !rf);
  };
  // The Session card's **recent links** (§4.5 item 4, §4.5a, TD-543): the record's `links`, the URLs the
  // session printed, newest first, each drawn as its host and path (the scheme dropped, the middle elided
  // past forty-eight characters), a GitHub pull request or issue as *owner/repo#n*; the full URL and the
  // time it was printed on hover; a plain click opens it in a new tab, `noopener`, as the pane's Ctrl+click
  // does. Nothing is fetched for it. "" when the record holds none.
  AO.shortLink = function (url) {
    const gh = /^https?:\/\/github\.com\/([^/]+)\/([^/]+)\/(?:pull|issues)\/(\d+)(?:[/?#]|$)/.exec(url);
    if (gh) return `${gh[1]}/${gh[2]}#${gh[3]}`;
    const bare = url.replace(/^https?:\/\//, "");
    return bare.length > 48 ? `${bare.slice(0, 30)}…${bare.slice(-17)}` : bare;
  };
  AO.recentLinks = function (v) {
    const links = v.links || [];
    return links.map((k) => {
      const url = String(k.url || "");
      if (!/^https?:\/\//.test(url)) return "";
      const title = esc(`${url}${k.at ? ` — printed ${String(k.at).slice(0, 16).replace("T", " ")}Z` : ""}`);
      return `<div><a href="${esc(url)}" target="_blank" rel="noopener" title="${title}">${esc(AO.shortLink(url))}</a></div>`;
    }).join("");
  };
  // …painted into its row and term from the view and each delta: shown with the first URL, hidden with none
  AO.paintLinks = function (v, row, dt) {
    const rl = AO.recentLinks(v);
    row.innerHTML = rl;
    row.classList.toggle("hidden", !rl); dt.classList.toggle("hidden", !rl);
  };
  // The provider the page registers beside the web-links addon when the Session card has an editor button:
  // a row with candidates asks the `paths` route once — the answer kept by the row's text until
  // `clear` (a re-attach) — and the runs the host resolved are links; a failed ask is no link and is
  // remembered nowhere, so the next hover asks again. **A path that wraps is one link** (§4.6, TD-1259):
  // the row is read in its logical line, through `AO.cutRows`' view so a row the program cut at the width
  // joins as it does for the addon — back while a row is wrapped, forward while the next is, as far as
  // `AO.PATH_JOIN` characters — and a run of the joined text on this row is a link whose range spans the
  // rows; the runs of the row alone are asked beside them, so a joined row that runs two words together
  // takes no link a row had before.
  AO.PATH_JOIN = 2048;
  AO.pathProvider = function (term, id, editor, fetchPaths, rec) {
    const known = new Map();
    let era = 0;  // an answer that lands after a `clear` belongs to the attach before it
    const ask = fetchPaths || ((runs) => fetch(`/api/sessions/${encodeURIComponent(id)}/paths`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ runs }),
    }).then((r) => (r.ok ? r.json() : Promise.reject(r.status))));
    return {
      clear: () => { known.clear(); era += 1; },
      provideLinks(y, callback) {
        const buf = AO.cutRows(term).buffer.active;
        const line = (i) => (i >= 0 ? buf.getLine(i) : undefined);
        const own = line(y - 1) ? line(y - 1).translateToString(true) : "";
        let top = y - 1, bottom = y - 1, size = own.length;
        while (top > 0 && line(top) && line(top).isWrapped && size < AO.PATH_JOIN) {
          top -= 1; size += line(top).translateToString(false).length;
        }
        while (line(bottom + 1) && line(bottom + 1).isWrapped && size < AO.PATH_JOIN) {
          bottom += 1; size += line(bottom).translateToString(true).length;
        }
        // each character of the joined text as its row and cell: a wide character is one character over two cells
        let text = "", off = 0;
        const at = [];
        for (let i = top; i <= bottom && line(i); i++) {
          const row = line(i), t = row.translateToString(i === bottom), cellOf = [];
          if (i === y - 1) off = text.length;
          if (row.getCell) {
            for (let x = 0; x < row.length; x++) {
              const c = row.getCell(x);
              if (!c || c.getWidth() === 0) continue;
              for (let k = 0; k < (c.getChars() || " ").length; k++) cellOf.push(x);
            }
          }
          for (let k = 0; k < t.length; k++) at.push({ x: (k < cellOf.length ? cellOf[k] : k) + 1, y: i + 1 });
          text += t;
        }
        const joined = AO.pathRuns(text).filter((r) => at[r.start].y <= y && y <= at[r.end - 1].y);
        const alone = AO.pathRuns(own).map((r) => ({ ...r, start: r.start + off, end: r.end + off }))
          .filter((r) => !joined.some((j) => j.start === r.start && j.end === r.end));
        // eight runs, each with its pieces (TD-1262) and a brace set's expansions (TD-1989), asked eight paths at a time
        let whole = 0;
        const runs = [...joined, ...alone].filter((r) => (r.piece || r.choice > 0 ? whole <= 8 : ++whole <= 8));
        if (!runs.length) { callback(undefined); return; }
        // a joined run the host resolved wins over a run of the row alone it covers
        const links = (paths) => runs.filter((r) => paths[r.path]).filter((r, i, ok) =>
          !ok.slice(0, i).some((k) => r.start < k.end && k.start < r.end)).map((r) => ({
          range: { start: at[r.start], end: at[r.end - 1] },
          text: r.run,
          decorations: { underline: true, pointerCursor: true },
          activate: (event) => AO.pathLink(event, editor, paths[r.path], r.line, r.col),
          // the held press on a phone (TD-1299): the hover records the link, its open this link's own
          ...(rec ? {
            hover: () => rec.record({ uri: r.run, open: (ev) => AO.pathLink(ev, editor, paths[r.path], r.line, r.col) }),
            leave: () => rec.clear({ uri: r.run }),
          } : {}),
        }));
        const key = `${editor.cwd || ""}|${off}|${text}`;  // keyed by the record's `cwd` as well (TD-1988)
        if (known.has(key)) { const l = links(known.get(key)); callback(l.length ? l : undefined); return; }
        const asked = era;
        const want = [...new Set(runs.map((r) => r.path))], batches = [];
        for (let i = 0; i < want.length; i += 8) batches.push(want.slice(i, i + 8));
        Promise.all(batches.map((b) => ask(b))).then((all) => {
          const paths = Object.assign({}, ...all.map((got) => (got && got.paths) || {}));
          if (asked === era) known.set(key, paths);
          const l = links(paths); callback(l.length ? l : undefined);
        }, () => callback(undefined));
      },
    };
  };
  // **a cut row is one line** (§4.6, TD-494): a program that breaks its own lines at the width prints
  // rows with no wrap mark, so the addon would read a URL wider than the pane as a cut URL and rows
  // that are no link.
  // The addon reads the screen through this view, where a row reads as wrapped when the row above
  // is full to its last column and it begins with a URL character that starts no `scheme://` of
  // its own; the addon's regex still decides what a link is, and its range spans the rows.
  AO.cutRows = function (term) {
    const scheme = /^[A-Za-z][A-Za-z0-9+.-]*:\/\//, urlChar = /^[^\s"'!*(){}|\\^<>`]/;
    const cut = (buf, y, line) => {
      const prev = y > 0 && buf.getLine(y - 1);
      if (!prev || !prev.length) return false;
      const last = prev.getCell(prev.length - 1), tail = last ? last.getChars() : "";
      const head = line.translateToString(true);
      return tail !== "" && !/\s/.test(tail) && urlChar.test(head) && !scheme.test(head);
    };
    const view = (buf) => ({
      getNullCell: () => buf.getNullCell(),
      getLine: (y) => {
        const line = buf.getLine(y);
        if (!line || line.isWrapped || !cut(buf, y, line)) return line;
        return { isWrapped: true, length: line.length, getCell: (x, c) => line.getCell(x, c),
          translateToString: (t, a, b) => line.translateToString(t, a, b) };
      },
    });
    return {
      registerLinkProvider: (p) => term.registerLinkProvider(p),
      buffer: { get active() { return view(term.buffer.active); } },
    };
  };
  // ---- the Prompts card (design §4.5 *The Prompts card*, §4.6 *A jump to a prompt*, TD-977) ----
  // Who sent a row, drawn before its text where it is not the person: *the brief*, *the policy* for the
  // home's own fixed lines, else a session's name as the view gives it (`from_name`). Pure, for a test.
  AO.promptSender = function (p) {
    const f = (p && p.from) || "person";
    if (f === "person") return "";
    if (f === "brief") return "the brief";
    if (f === "system") return "the policy";
    return String(p.from_name || f);
  };
  // What a press on row `i` sends (§4.6): the drawn openings and their `whole` marks of the card's
  // prompts from the newest down to the pressed one, those without one left out; null when the pressed
  // one has none — a miss at the page, and nothing is sent. Pure, for a test.
  AO.jumpOpenings = function (prompts, i) {
    const has = (x) => !!x && typeof x.drawn === "string" && x.drawn !== "";
    const list = prompts || [];
    if (!has(list[i])) return null;
    return list.slice(0, i + 1).filter(has).map((x) => ({ drawn: x.drawn, whole: !!x.whole }));
  };
  AO.JUMP_WAIT = 7000;  // the bridge's `JUMP_WITHIN` and two seconds more (§4.6 *The answer*)
  // One press pending at a time (§4.6 *The answer*): `send(openings)` puts the jump on the socket and
  // answers false when it cannot. `press` resolves true on `{jumped: true}`; false on `{jumped: false}`,
  // on no frame within `JUMP_WAIT`, on a socket that closed first (`closed`) or on one that was not open;
  // and returns null for a press while one waits, which is ignored. A frame with no press pending is
  // dropped. Pure, for a test: `timers` stands in for setTimeout.
  AO.jumper = function (send, timers) {
    const t = timers || { set: (f, ms) => setTimeout(f, ms), clear: (h) => clearTimeout(h) };
    let pending = null;
    const settle = (ok) => {
      if (!pending) return;
      const p = pending; pending = null;
      if (p.timer != null) t.clear(p.timer);
      p.resolve(ok);
    };
    return {
      press(openings) {
        if (pending) return null;
        return new Promise((resolve) => {
          pending = { resolve, timer: null };
          let sent = false;
          try { sent = send(openings); } catch (e) { sent = false; }  // a socket closing under the send
          if (!sent) { settle(false); return; }
          if (pending) pending.timer = t.set(() => settle(false), AO.JUMP_WAIT);
        });
      },
      frame(c) { const was = !!pending; settle(!!(c && c.jumped)); return was; },
      closed() { settle(false); },
      busy() { return !!pending; },
    };
  };
  // The card's rows (§4.5a *Focus side panel* **Prompts**): each one press, its time (age and date on
  // hover), the sender where it is not the person, the prompt's first line, and under it in grey the
  // reply's first line; the press's hover the prompt's opening. A row in `missed` (its `at`) says *not in
  // the terminal's history* with **Transcript** opened at it; with `gone` (no pane) every row is the
  // Transcript alone. Pure, for a test.
  AO.promptsHtml = function (prompts, id, missed, gone) {
    const pad = (n) => String(n).padStart(2, "0");
    return (prompts || []).map((p, i) => {
      const at = String(p.at || ""), d = new Date(Date.parse(at));
      const time = isNaN(d) ? "" : `${pad(d.getHours())}:${pad(d.getMinutes())}`;
      const hover = isNaN(d) ? at : `${AO.fmtShortAge(at)} ago · ${d.toLocaleString()}`;
      const who = AO.promptSender(p), first = String(p.text || "").split("\n")[0];
      const reply = String(p.reply || "").split("\n")[0];
      const href = `/transcript/${encodeURIComponent(id)}?at=${encodeURIComponent(at)}`;
      const link = `<a href="${esc(href)}" target="_blank" rel="noopener">Transcript</a>`;
      const miss = gone ? `<div class="prmiss meta">${link}</div>`
        : missed && missed.has(at) ? `<div class="prmiss meta">not in the terminal's history · ${link}</div>` : "";
      return `<div class="prow"><button class="prbtn" type="button" data-i="${i}" title="${esc(p.text || "")}"${gone ? " disabled" : ""}>`
        + `<span class="prline"><span class="meta prtime" title="${esc(hover)}">${esc(time)}</span>`
        + `${who ? `<span class="prfrom">${esc(who)}</span>` : ""}<span class="prtext">${esc(first)}</span></span>`
        + `${reply ? `<span class="prreply">${esc(reply)}</span>` : ""}</button>${miss}</div>`;
    }).join("");
  };
  // …its summary, grey: *n · last <age>* (§4.5 *The Prompts card*)
  AO.promptsSummary = function (prompts) {
    const list = prompts || [];
    if (!list.length) return "";
    const age = AO.fmtShortAge(list[0].at);
    return age ? `${list.length} · last ${age} ago` : String(list.length);
  };
  // The card's two tabs (§4.5 *The Prompts card*, *Two tabs*; TD-3247, built by TD-3249): the one shown — the one this
  // browser chose last where it is drawn, else Sent where it is drawn, else Saved; null where neither is (no card).
  AO.promptTab = function (chosen, sentOn, savedOn) {
    if (chosen === "saved" && savedOn) return "saved";
    if (chosen === "sent" && sentOn) return "sent";
    return sentOn ? "sent" : savedOn ? "saved" : null;
  };
  // The filter (§4.5 *The Prompts card*, *The filter*): a field over a tab of more than eight rows; the rows whose
  // text holds what is typed stay, case ignored, in their order. True per row kept. Pure, for a test.
  AO.PROMPT_FILTER_PAST = 8;
  AO.filterKeep = function (texts, q) {
    const w = String(q || "").toLowerCase();
    return texts.map((t) => !w || String(t || "").toLowerCase().includes(w));
  };
  // …what each row's text is: a Sent row's prompt; a Saved row's title and body, or a row that does not read its
  // file name and why
  AO.sentFilterTexts = (prompts) => (prompts || []).map((p) => String(p.text || ""));
  AO.savedFilterTexts = (rows) => (rows || []).map((r) => (r.error ? `${r.file}\n${r.error}` : `${r.title}\n${r.body}`));
  // A Saved row (§4.5 *Saved prompts*, *A row*): the title, *pinned* where it is, under it in grey the body's first
  // line that is not blank, cut with *…* by the column; its hover the body's opening, or `why` while the composer's box
  // is disabled (then a press does nothing); ✎ at its right where the editor has a file form. A row that does not
  // read is its file name and why, no press, its ✎ kept. `picked` is the row last picked (its file). Past 200 files
  // the foot of the list says how many more were not read. Pure, for a test.
  AO.savedHtml = function (rows, more, picked, why) {
    const edit = (r) => (r.file_link && r.file_link.url
      ? `<a class="editor sedit" href="${esc(r.file_link.url)}" data-label="${esc(r.file_link.label || "")}"${r.file_link.folder ? ` data-folder="${esc(r.file_link.folder)}" data-wait="${esc(r.file_link.wait ?? "")}"` : ""} title="edit ${esc(r.file)} in ${esc(r.file_link.label || "your editor")}" aria-label="edit ${esc(r.file)}">✎</a>`
      : "");
    const list = (rows || []).map((r, i) => {
      if (r.error) {
        return `<div class="prow srow bad" data-i="${i}"><div class="prbtn sbad"><span class="prline"><span class="prtext mono">${esc(r.file)}</span></span>`
          + `<span class="prreply">${esc(r.error)}</span></div>${edit(r)}</div>`;
      }
      const mark = picked && picked === r.file ? " picked" : "";
      return `<div class="prow srow${mark}" data-i="${i}"><button class="prbtn" type="button" data-i="${i}" title="${esc(why || r.opening || "")}"${why ? ' aria-disabled="true"' : ""}>`
        + `<span class="prline"><span class="prtext">${esc(r.title)}</span>${r.pinned ? `<span class="meta spinned">pinned</span>` : ""}</span>`
        + `<span class="prreply">${esc(r.first || "")}</span></button>${edit(r)}</div>`;
    }).join("");
    const tail = more ? `<div class="meta smore">and ${more} more in the folder, not read</div>` : "";
    return list ? list + tail : `<div class="note snone">no saved prompts</div>${tail}`;
  };
  // …the tab's foot (§4.5 *The page edits no prompt*): **+ New** and **Open folder** where the editor has a file form,
  // else the folder's path. Pure, for a test.
  AO.savedFoot = function (o) {
    if (!o || !o.file_form) return o && o.folder ? `<span class="meta mono sfolder" title="your saved prompts' folder">${esc(o.folder)}</span>` : "";
    const fl = o.folder_link && o.folder_link.url
      ? `<a class="btn sm editor" href="${esc(o.folder_link.url)}" data-label="${esc(o.folder_link.label || "")}" id="savedfolder" title="open ${esc(o.folder)} in ${esc(o.folder_link.label || "your editor")}">Open folder</a>` : "";
    return `<button type="button" class="btn sm" id="savednew" title="make untitled.md in ${esc(o.folder)} and open it in your editor">+ New</button>${fl}`;
  };
  // A pinned chip as the template's `pin_chip` draws it (TD-3248): drawn again from the Saved tab's read (TD-3249)
  AO.pinChipHtml = function (p, cls, idx, hide) {
    const t = String(p.title || ""), label = t.length <= 24 ? t : t.slice(0, 23) + "…";
    return `<button type="button"${hide ? " hidden" : ""}${idx !== undefined && idx !== null ? ` data-i="${idx}"` : ""} class="${esc(cls)} pinchip"`
      + ` data-text="${esc(p.body || "")}" data-file="${esc(p.file || "")}" title="${esc(t)}&#10;${esc(p.opening || "")}">${esc(label)}</button>`;
  };
  // ---- the phone's one screen (design §4.5 *Phone layout*, §4.5a *the strip*, *the sheet*, *the switcher*; TD-1299) ----
  // The narrow query kept with its latch, the visual viewport the screen is pinned to, the strip, and the sheets
  // over the terminal — one open at a time, the dim under it. A crossing relays the page out in place: the CSS
  // follows `html.phonefocus`, and `relaid` tells the page so it refits once. Drawn on a scheduled record too,
  // which has no terminal. `opened()` is what the grid reads: while a sheet is open none is sent.
  const SHEET_MARKS = ["#fready", "#fsuspended", "#fstop", "#foow", "#fwait", "#frw", "#fbc", "#frestarted", "#fgated", "#fbrief"];
  AO.phoneFocus = function (s, popped) {
    const root = document.documentElement, body = document.body;
    const mq = window.matchMedia ? window.matchMedia(AO.NARROW_Q) : null;
    const hooks = { relaid: [], closed: [] };
    const editing = () => {
      const a = document.activeElement;
      return !!a && (a.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName));
    };
    let narrow = AO.isNarrow(), open = null, openCls = "open", card = null;
    const vv = window.visualViewport;
    // iOS shrinks neither `dvh` nor the layout for its keyboard and scrolls the page to a focused field: the
    // screen takes the visual viewport's height and offset instead, read on its `resize` and `scroll`
    const viewport = () => {
      if (!vv || !narrow) { root.style.removeProperty("--vvh"); root.style.removeProperty("--vvt"); return; }
      root.style.setProperty("--vvh", `${Math.round(vv.height)}px`);
      root.style.setProperty("--vvt", `${Math.max(0, Math.round(vv.offsetTop))}px`);
    };
    if (vv) { vv.addEventListener("resize", viewport); vv.addEventListener("scroll", viewport); }
    // a Fit to window press holds the layout from the press until its hold ends, as a focused field does (TD-1948)
    let holding = false;
    const relay = () => {
      const n = AO.narrowNext(narrow, !!(mq && mq.matches), !!popped || body.classList.contains("popped"), editing() || holding);
      if (n === narrow) return;
      narrow = n; root.classList.toggle("phonefocus", n);
      if (!n) close();  // not quiet: the composer's sheet folds the composer back (its `closed` hook) on a crossing
      viewport();
      hooks.relaid.forEach((f) => f(n));
    };
    if (mq && mq.addEventListener) mq.addEventListener("change", relay);
    // read again after a blur at the next `visualViewport` `resize` or one second on, whichever is first, so a control
    // that takes focus as it is pressed (more ▾'s toggle) reads the query once the keyboard has fallen (TD-1948)
    document.addEventListener("focusout", () => {
      let t = null, done = false;
      const go = () => { if (done) return; done = true; clearTimeout(t); if (vv) vv.removeEventListener("resize", go); relay(); };
      t = setTimeout(go, 1000);
      if (vv) vv.addEventListener("resize", go);
    });
    relay(); viewport();
    // the sheets: one open at a time over a dimmed Focus; closing one gives the terminal its refit
    const scrim = $("#fscrim");
    const putBack = () => {
      if (!card) return;
      const { el, mark, was } = card; card = null;
      if (mark.parentNode) { mark.parentNode.insertBefore(el, mark); mark.remove(); }
      el.open = was;
    };
    function close(quiet) {
      if (!open) return;
      const el = open; open = null;
      el.classList.remove(openCls);
      if (scrim) scrim.classList.remove("open");
      putBack();
      if (!quiet) hooks.closed.forEach((f) => f(el));
    }
    function show(el, cls) {
      if (!el || !narrow) return;
      if (open && open !== el) close();
      open = el; openCls = cls || "open";
      el.classList.add(openCls);
      if (scrim && openCls === "open") scrim.classList.add("open");
    }
    if (scrim) scrim.addEventListener("click", () => close());
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && open && openCls === "open") { e.preventDefault(); close(); } });
    // a downward drag closes a sheet that is scrolled to its top
    $$(".nsheet").forEach((sh) => {
      let y0 = null;
      sh.addEventListener("touchstart", (e) => { y0 = sh.scrollTop <= 0 && e.touches.length === 1 ? e.touches[0].clientY : null; }, { passive: true });
      sh.addEventListener("touchend", (e) => {
        const t = e.changedTouches && e.changedTouches[0];
        if (y0 != null && t && t.clientY - y0 > 60 && sh.scrollTop <= 0) close();
        y0 = null;
      }, { passive: true });
    });
    // **the strip**: its session, its ▲ n, its ⋯'s dot; kept from the delta as the identity line is
    let rows = [];
    const swEl = $("#fswitch");
    try { rows = JSON.parse((swEl && swEl.dataset.rows) || "[]") || []; } catch (e) { rows = []; }
    const drawNeeds = () => {
      const nb = $("#fneeds"); if (!nb) return;
      const got = AO.needsOf(rows, s.id);
      nb.classList.toggle("hidden", !got.n);
      $("#fneedsn").textContent = String(got.n);
      nb.dataset.to = got.first || "";
    };
    const nb = $("#fneeds");
    if (nb) nb.addEventListener("click", () => { if (nb.dataset.to) location.href = `/focus/${encodeURIComponent(nb.dataset.to)}`; });
    drawNeeds();
    // shown where neither it nor an ancestor is hidden: the more ▾'s entries go with it once the pane is gone (TD-1997)
    const shown = (el) => {
      if (!el) return false;
      for (let n = el; n && n !== document.body; n = n.parentElement) if (n.hidden || n.classList?.contains("hidden")) return false;
      return true;
    };
    const drawnSheetLabel = (src) => (src.textContent || "").replace(/^\S\s+/, "").trim();
    // **the sheet**: the marks as chips, the acts as their own controls are drawn, the cards' rows and summaries
    const fill = () => {
      const chips = $("#fsheetchips");
      if (chips) chips.replaceChildren(...SHEET_MARKS.map((sel) => $(sel)).filter(shown).map((m) => {
        const c = m.cloneNode(true); c.removeAttribute("id"); return c;
      }));
      $$("#fsheet [data-for]").forEach((b) => {
        const src = document.getElementById(b.dataset.for);
        // the sheet's toggle sits after Paste whichever way it points, and its first, filled act is Take over
        // alone (§4.5a *Focus, narrow*): Hand back, on the acts line's slot, is drawn at the toggle's place
        const back = b.dataset.for === "fmodemenu" && shown($("#fmodeact")) && $("#fmodeact").dataset.unattended === "0";
        const lead = b.dataset.for === "fmodeact" && !!src && src.dataset.unattended === "0";
        b.classList.toggle("hidden", !(shown(src) || back) || lead);
        // the sheet's Hand back takes the slot's warning fill, and drops it once the slot reads Take over (TD-1568)
        if (b.dataset.for === "fmodemenu") b.classList.toggle("tko", back && $("#fmodeact").classList.contains("tko"));
        // a press out on its control draws the act off, its verb for its label (§4.5 screen 6 rule 2, TD-1997)
        const marked = AO.pressMarked(src);
        b.disabled = !!(src && (src.disabled || marked));
        const al = $(".al", b) || (b.classList.contains("shrow") ? $("span:not(.gl):not(.m)", b) : null);
        if (al && !("sheetLabel" in al.dataset)) al.dataset.sheetLabel = al.textContent;
        if (al && src && marked) al.textContent = src.dataset.pressVerb || drawnSheetLabel(src);
        else if (al && src && /^fmode/.test(src.id)) al.textContent = src.textContent.trim();
        else if (al && src && src.id === "tfit") al.textContent = src.textContent.replace(/^⤢\s*/, "").trim();  // or Cancel fit
        else if (al) al.textContent = al.dataset.sheetLabel;
      });
      const text = (sel) => { const e = $(sel); return e ? e.textContent.trim() : ""; };
      const checks = $$("#checks > div");
      const sums = {
        working: text("#workingtext"), prompts: text("#promptscount"), git: text("#gitline"), reports: text("#reportscount"),
        inbox: text("#inboxcount"), sent: text("#sentcount"), members: text("#memberscount"),
        ready: checks.length ? `${checks.filter((c) => c.classList.contains("ok")).length} of ${checks.length}` : "",
        session: text('details.side[data-side="session"] > summary .meta'),
      };
      $$("#fsheet [data-card]").forEach((b) => {
        const c = $(`details.side[data-side="${b.dataset.card}"]`);
        b.classList.toggle("hidden", !c || c.classList.contains("hidden"));
        const m = $(".m", b); if (m) m.textContent = sums[b.dataset.card] || "";
      });
    };
    const more = $("#fmore");
    const dot = () => { if (more) more.classList.toggle("dotted", SHEET_MARKS.some((sel) => shown($(sel)))); };
    if (more) more.addEventListener("click", () => { fill(); show($("#fsheet")); });
    const sheet = $("#fsheet");
    if (sheet) sheet.addEventListener("click", (e) => {
      const act = e.target.closest("[data-for]");
      if (act) { const src = document.getElementById(act.dataset.for); close(); if (src && !src.disabled) src.click(); return; }
      const row = e.target.closest("[data-card]");
      if (!row) return;
      // the side panel's very card, moved into a sheet of its own while it is open, and put back after
      const el = $(`details.side[data-side="${row.dataset.card}"]`); if (!el) return;
      close(true);
      const mark = document.createComment("card");
      el.parentNode.insertBefore(mark, el);
      card = { el, mark, was: el.open };
      $("#fcardbody").appendChild(el); el.open = true;
      $("#fcardtitle").textContent = $("span:not(.gl):not(.m)", row).textContent;
      show($("#fcardsheet"));
    });
    const back = $("#fcardback");
    if (back) back.addEventListener("click", () => { close(true); fill(); show($("#fsheet")); });
    // **the switcher**: every record in the Sessions page's order, this one *here*; a press opens its Focus here
    const drawSwitch = () => {
      const list = $("#fswitchlist"); if (!list) return;
      list.innerHTML = AO.switchGroups(rows).map((g) => `<div class="sgroup">${esc(g.label)}</div>` + g.rows.map((r) =>
        `<a class="srow${r.here ? " here" : ""}" href="/focus/${encodeURIComponent(r.id)}"><span class="sdot s-${esc(AO.stateClass(r.state))}"></span>`
        + `<span class="grow"><div class="nm">${esc(r.name)}</div><div class="sub">${esc(r.here ? `here${r.sub ? ` · ${r.sub}` : ""}` : r.sub)}</div></span>`
        + `<span class="age">${esc(AO.fmtShortAge(r.since))}</span></a>`).join("")).join("");
    };
    const who = $("#fwho");
    if (who) who.addEventListener("click", () => { drawSwitch(); show(swEl); });
    // a sideways swipe on the strip walks the switcher's order (TD-1301); its lift's click is the swipe's, not a press
    const strip = $("#fstrip");
    if (strip) {
      const sw = AO.swipeTrack();
      strip.addEventListener("touchstart", (e) => sw.start(e), { passive: true });
      strip.addEventListener("touchmove", (e) => sw.move(e), { passive: true });
      strip.addEventListener("touchcancel", () => sw.cancel(), { passive: true });
      strip.addEventListener("touchend", (e) => {
        const g = sw.end(e);
        if (!g || !narrow) return;
        const to = AO.swipeTarget(rows, s.id, g.dx, g.dy, g.x0, window.innerWidth);
        if (!to) return;
        if (e.cancelable) e.preventDefault();
        location.href = `/focus/${encodeURIComponent(to)}`;
      }, { passive: false });
    }
    return {
      narrow: () => narrow,
      opened: () => !!open,
      editing,
      // a Fit to window press's hold: the layout held while it runs, the query read again once it ends
      hold(on) { holding = !!on; if (!on) relay(); },
      show, close,
      relaid: (f) => hooks.relaid.push(f),
      closed: (f) => hooks.closed.push(f),
      render(v) {
        const d = $("#fwhodot"); if (d) d.className = `sdot s-${v.state_class || AO.stateClass(v.state)}`;
        const st = $("#fwhost"); if (st) st.textContent = `${v.state_label || v.state || ""}${v.age ? ` ${v.age}` : ""}`;
        const md = $("#fsheetmode"); if (md) md.textContent = v.unattended ? "unattended" : "interactive";
        const mine = rows.find((r) => r.id === s.id);
        if (mine && v.state && mine.state !== v.state) { mine.state = v.state; mine.since = new Date().toISOString(); }
        dot();
        if (open === sheet) fill();
      },
      // another record moved (the light stream's `state`, `SHAPE_KEYS`) or went
      state(id, state) {
        const r = rows.find((x) => x.id === id);
        if (r) { if (r.state !== state) { r.state = state; r.since = new Date().toISOString(); } }
        else rows.push({ id, name: id, state, sub: "", since: new Date().toISOString(), here: false });
        drawNeeds();
        if (open === swEl) drawSwitch();
      },
      gone(id) { rows = rows.filter((x) => x.id !== id); drawNeeds(); if (open === swEl) drawSwitch(); },
    };
  };
  // a popped Focus whose record was forgotten says so and stays: the `gone` event's, and a scheduled page's Cancel
  AO.focusForgotten = (name) => {
    const b = $("#fbanner");
    if (b) {
      b.textContent = "This session was forgotten: its record is gone. Close this window when you are done with it.";
      b.classList.remove("hidden");
    }
    focusGone = true;
    document.title = `${name} · forgotten`;
    AO.focusIcon({ state_class: "exited" });
  };
  // a login's tools shell (design §4.5a *Focus: a login's tools shell*, TD-3822): the line over the terminal is asked
  // for again while the page is looked at, until nothing is left to do; its button closes the shell and goes to Tools
  AO.TOOLS_SHELL_MS = 3000;
  AO.toolsShell = function (id, line) {
    const box = $("#ftoolsshell"), said = $("#ftoolssaid"), b = $("#ftoolsclose"); if (!box) return;
    const draw = (l) => { said.textContent = l.said; box.classList.toggle("done", !!l.done); b.classList.toggle("primary", !!l.signed); };
    let timer = null;
    const stop = () => { clearInterval(timer); timer = null; };
    const ask = async () => {
      if (document.hidden) return;
      try {
        const r = await fetch(`/api/tools/shell/${encodeURIComponent(id)}`); if (!r.ok) return;
        const l = await r.json(); if (!l.said) return;
        draw(l); if (l.done) stop();
      } catch (e) { /* the home is away: the line stands and is asked for again */ }
    };
    if (!line.done) timer = setInterval(ask, AO.TOOLS_SHELL_MS);
    b.addEventListener("click", async () => {
      b.disabled = true; stop();
      try { await act(id, "close", {}, {}); location.href = "/tools"; }
      catch (e) { said.textContent = e.message; b.disabled = false; }
    });
  };
  AO.focus = function (s, popped) {
    const phone = AO.phoneFocus(s, popped);
    // the terminal takes focus from ⌨ alone on a phone, so nothing raises the keyboard unasked (§4.5 *Phone layout*)
    const toTerm = () => { if (!phone.narrow()) term.focus(); };
    const id = s.id;
    // §4.5a *Git card: the pick · ↑ · ↓* (TD-856, built by TD-862): read through the page's `git_files` route
    const gitPick = $("#gitpicksel") ? AO.gitPick(
      { sel: $("#gitpicksel"), up: $("#gitup"), down: $("#gitdown"), line: $("#gitpickline"), files: $("#gitfiles") },
      (pick) => fetch(`/api/sessions/${encodeURIComponent(id)}/git_files?pick=${encodeURIComponent(pick)}`)
        .then((r) => r.json().then((j) => (r.ok && !j.error ? j : Promise.reject(new Error(j.error || j.detail || r.status))))),
    ) : null;
    const iconLook = AO.focusIconLook(document, AO.focusIcon);
    document.title = AO.focusTitle(s);
    iconLook(s);
    // §4.5a **Reports** (TD-150): the heading's **i** mark opens its paragraph in place, as the
    // Inbox's do; it sits in the panel's `<summary>`, so the press must not also fold the panel
    const imark = $("#i-reports"), info = $("#info-reports");
    if (imark && info) imark.addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      info.hidden = !info.hidden; imark.setAttribute("aria-expanded", info.hidden ? "false" : "true");
    });
    if (popped) {
      // design §4.5 *Pop out* (TD-046): say so to this browser's other tabs, and keep the size and
      // position the person gives the window, per session, as a team's fold is kept.
      AO.poppedId = id;
      if (popChan()) popChan().postMessage({ open: id });
      const keep = () => store.set(`win.${id}`, { w: window.outerWidth, h: window.outerHeight, x: window.screenX, y: window.screenY });
      let t = null;
      window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(keep, 500); });
      window.addEventListener("pagehide", () => { keep(); if (popChan()) popChan().postMessage({ closed: id }); });
    }
    // scrollback: 0 — tmux owns the history (TD-022), and the mouse is the browser's (TD-174): the
    // attach sets no mouse option, so tmux asks for no tracking, a plain drag selects here and
    // Shift+click grows it. The wheel and Shift+PageUp/PageDown reach tmux's history by scroll
    // messages (below); a local buffer would only ever hold stale repaints.
    // a press that reloaded this page said its toast here, once, on this id's next load (TD-1997)
    try {
      const said = sessionStorage.getItem(`ao.focussaid.${id}`);
      if (said) { sessionStorage.removeItem(`ao.focussaid.${id}`); AO.toast(said, true); }
    } catch (e) { /* no storage: the toast is lost, the reloaded page still draws the effect */ }
    if (s.state === "scheduled") {
      // §6 *Start time*: no pane yet, so no terminal — the banner stands, and the page looks again
      // while it waits, so the session's terminal appears once the agent has started it
      // — but never under a person's hands: an open dialog (a Message… being written) or a field
      // with the focus puts the look off until they are done, nor while a press is out (TD-1997)
      AO.scheduledId = id; AO.scheduledName = s.name;
      const busy = () => !!document.querySelector("dialog[open]") || ["INPUT", "TEXTAREA"].includes((document.activeElement || {}).tagName)
        || Object.keys(AO.inflight).some((k) => k.startsWith("press:"));
      // its start due (the view's `starting`), every 2 s until a load finds it started or 20 s past it
      const due = !!($("#fscheduled") && $("#fscheduled").dataset.starting);
      AO.scheduledLook = setInterval(() => { if (!busy()) location.reload(); }, due ? 2000 : 20000);
      return;
    }
    // the held press's recorder (TD-1299): each of the terminal's link readers is given its `hover` / `leave`
    const rec = AO.linkPress();
    const term = new Terminal({ ...AO.TERM_OPTS, theme: { ...AO.TERM_THEME }, scrollback: 0, allowProposedApi: true, linkHandler: AO.paneLinkHandler($("#term"), rec) });
    AO.termUnicode(term);
    const links = new WebLinksAddon.WebLinksAddon((e, uri) => AO.paneLink(e, uri), AO.webLinkOptions(rec));  // on a read-only Focus too
    term.loadAddon({ activate: (t) => links.activate(AO.cutRows(t)), dispose: () => links.dispose() });
    // **a path is a link** (TD-501): only where the Session card draws its editor button; the editor object
    // carries the record's folder fields (`AO.focusCwd`, TD-1988), read again with each view
    AO.focusCwd(s.editor, s);
    const pathLinks = s.editor && s.editor.file ? AO.pathProvider(term, id, s.editor, undefined, rec) : null;
    if (pathLinks) term.registerLinkProvider(pathLinks);
    // **The terminal draws at the pane's grid, not at its box's** (§4.6, TD-1919): it opens here, is sized by the
    // bridge's `grid` frame (`term.resize`), never by its box, and sits in the box (`.termbox`, the scroll container)
    // at the grid's own pixel size; the page sends no grid. Vertically the box shows a run of the grid's rows
    // (`AO.viewStart`, `AO.viewKeep`), sideways it scrolls from the left.
    const boxEl = $("#term");
    term.open(boxEl);
    AO.termRenderer(term);
    // the helper text box takes the focus without the browser moving the box itself
    if (term.textarea) {
      const ta = term.textarea, focus0 = ta.focus;
      ta.focus = function (o) { return focus0.call(ta, { ...(o || {}), preventScroll: true }); };
    }
    // the renderer's CSS cell; null before it has measured
    const cell = () => {
      const d = term._core && term._core._renderService && term._core._renderService.dimensions;
      return d && d.css && d.css.cell && d.css.cell.height > 0 ? d.css.cell : null;
    };
    const cellH = () => (cell() || {}).height || 16, cellW = () => (cell() || {}).width || 8;
    const px = (cs, k) => parseFloat(cs[k]) || 0;
    // the rows the box shows (its `clientHeight` less its padding, over the cell), never more than the grid's
    const shownRows = () => {
      const cs = getComputedStyle(boxEl), xt = $(".xterm", boxEl), xs = xt ? getComputedStyle(xt) : null;
      const gap = xs ? px(xs, "borderTopWidth") + px(xs, "borderBottomWidth") : 0;
      return Math.min(term.rows, AO.boxRows(boxEl.clientHeight, px(cs, "paddingTop") + px(cs, "paddingBottom") + gap, cellH()));
    };
    // **One helper measures** (§4.6 *Fit to window*): the box's rendered size less its padding and borders, and the
    // terminal's own border (the gap), over the cell — whether or not the sideways scrollbar shows
    const boxEdges = () => {
      const cs = getComputedStyle(boxEl), xt = $(".xterm", boxEl), xs = xt ? getComputedStyle(xt) : null;
      const x = px(cs, "paddingLeft") + px(cs, "paddingRight") + px(cs, "borderLeftWidth") + px(cs, "borderRightWidth")
        + (xs ? px(xs, "borderLeftWidth") + px(xs, "borderRightWidth") : 0);
      const y = px(cs, "paddingTop") + px(cs, "paddingBottom") + px(cs, "borderTopWidth") + px(cs, "borderBottomWidth")
        + (xs ? px(xs, "borderTopWidth") + px(xs, "borderBottomWidth") : 0);
      return { x, y };
    };
    // **The phone's kept pixels** (§4.6 *Fit to window*, TD-1948): the box with the keyboard and every sheet down,
    // kept on load and on any box change so, on the phone layout and never a box with no size, with the screen's
    // orientation they were kept in — dropped on a turn (pixels of another orientation than the screen's are stale)
    // or a crossing of the narrow query. On a phone the helper divides them by the current cell, so a pinch or a
    // font changes the grid with no new measurement; until some are kept it reads the live box.
    const orient = () => (window.screen && screen.orientation && screen.orientation.type)
      || (typeof window.orientation === "number" ? `deg${window.orientation}` : "");
    let kept = null, fitHold = null;  // the hold of a Fit to window press (below)
    const pxNow = () => { const r = boxEl.getBoundingClientRect(); return r.width > 0 && r.height > 0 ? { width: r.width, height: r.height, type: orient() } : null; };
    const keptNow = () => { if (kept && kept.type !== orient()) kept = null; return kept; };
    const keepBox = () => {
      if (!phone.narrow() || phone.editing() || phone.opened() || fitHold) return;
      const p = pxNow(); if (p) kept = p;
    };
    const gridOfPx = (p) => (p ? AO.gridOf(p, boxEdges(), cell()) : null);
    AO.boxGrid = () => gridOfPx((phone.narrow() && keptNow()) || boxEl.getBoundingClientRect());
    const lastTextRow = () => {
      const b = term.buffer.active;
      for (let i = term.rows - 1; i > 0; i--) {
        const line = b.getLine(b.viewportY + i);
        if (line && line.translateToString(true) !== "") return i;
      }
      return 0;
    };
    const viewAt = () => {
      const shown = shownRows(), cur = term.buffer.active.cursorY;
      return { shown, cur, auto: AO.viewStart(cur, lastTextRow(), shown, term.rows), maxStart: Math.max(0, term.rows - shown) };
    };
    // the view, set once an animation frame: on every cursor move, box change, face or size change and `grid` frame
    const keeper = AO.viewKeep();
    let viewFrame = 0, bytesSince = false, shownTop = -1;
    const showView = () => {
      viewFrame = 0;
      const v = viewAt();
      const top = keeper.frame(v.cur, bytesSince, v.auto, v.maxStart);
      bytesSince = false;
      if (top !== shownTop) {
        const xt = $(".xterm", boxEl);
        shownTop = top; boxEl.scrollTop = AO.viewScroll(top, cellH(), xt ? px(getComputedStyle(xt), "borderTopWidth") : 0);
      }
      // the cursor's column kept in view while the terminal has the focus, as keys are typed
      if (document.activeElement === term.textarea) {
        const x = term.buffer.active.cursorX * cellW(), w = boxEl.clientWidth;
        if (x < boxEl.scrollLeft) boxEl.scrollLeft = x;
        else if (x + cellW() > boxEl.scrollLeft + w) boxEl.scrollLeft = x + cellW() - w;
      }
      if (keeper.unsettled(v.cur)) schedule();
    };
    const schedule = () => { if (!viewFrame) viewFrame = requestAnimationFrame(showView); };
    // the terminal at the grid's pixel size (the renderer's canvas), a cell's room and its top gap under it so the
    // last run shows whole, and the view again
    const relayout = () => {
      const d = term._core && term._core._renderService && term._core._renderService.dimensions;
      const xt = $(".xterm", boxEl);
      if (xt && d && d.css && d.css.canvas && d.css.canvas.width > 0) {
        xt.style.width = `${d.css.canvas.width}px`;
        xt.style.height = `${d.css.canvas.height}px`;
        // a cell and the top gap: the scroll past the terminal's top border (`AO.viewScroll`) is never clamped short
        xt.style.marginBottom = `${cellH() + px(getComputedStyle(xt), "borderTopWidth")}px`;
      }
      shownTop = -1; schedule();
    };
    relayout();
    AO.termFont(term);
    AO.terms.push({ term, relayout });
    term.onCursorMove(schedule);
    term.onWriteParsed(schedule);
    let ws, delay = 500, paneGone = false, retry = null;
    // The terminal mark's state (`AO.termMark`, above), redrawn each second and on each change
    const mk = { retryAt: null, open: false, state: s.state, lastByte: null };
    const markEl = $("#ftermmark");
    // the soft-key row (§4.5a, TD-990): dimmed while the attach cannot take its keys — cosmetic, since a
    // press reads the same two things itself
    const softEl = $("#softkeys");
    const tlog = (...a) => console.info("[shiftlead] terminal", ...a, new Date().toISOString());
    // The disconnect card (`AO.dropCard`, above): drawn with the mark while it reads *reconnecting…*,
    // gone with it on the first pane byte; never over the pane, and the retry line is the terminal's.
    const dropEl = $("#fdrop");
    let dropShown = false;
    // The ending card (`AO.endCard`, §4.5a **ending card**, TD-1406): read once when the page draws the ending (and so
    // on a reload), drawn between the banner and the pane, in the pane's place when the pane is gone; where it stands
    // the disconnect card is never drawn.
    const endEl = $("#fend"), wrapEl = $("#termwrap");
    let endFor = null, endGot = null, endAt = null, endShown = false;
    const endPaint = (v) => {
      const c = AO.endCard(endGot, v, endAt, Date.now());
      const node = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
      const kids = [];
      if (!c || c.none) {
        kids.push(node("div", "ecnone dim", "no reading"));
      } else {
        const head = node("div", "echead");
        const money = node("span", "ecmoney", c.money);
        money.title = "API-equivalent at your weights where it reads ≈$ — a subscription's turns, never a bill; $ is a metered profile's bill (design §4.4 Spend per seat)";
        const tok = node("span", "", c.tok); tok.title = c.kinds;
        const rest = node("span", "ecmeta dim");
        rest.append(tok, ` in ${c.turns}` + (c.run ? `; ${c.run}` : ""));
        head.append(money, node("span", "ecwho", `spent by ${v.name || v.id}` + (c.since ? ` since ${c.since}` : "")), rest);
        kids.push(head);
        if (c.entries.length) {
          const by = node("div", "ecby");
          by.append(node("div", "ecbyh", "By entry"));
          for (const e of c.entries) {
            const row = node("div", "ecrow");
            const bar = node("span", "ecbar"); bar.style.width = `${e.pct}%`;
            const track = node("span", "ectrack"); track.append(bar);
            row.append(node("span", e.between ? "ecref dim" : "ecref mono", e.ref), track, node("span", "ecfig mono", e.figure));
            by.append(row);
          }
          kids.push(by);
        }
      }
      const foot = node("div", "ecfoot dim", c && c.asof ? `as of ${c.asof} · ` : "");
      const link = node("a", "", `Open ${v.name || v.id} in Spend`);
      link.href = v.team ? `/spend?team=${encodeURIComponent(v.team)}` : "/spend";
      foot.append(link);
      kids.push(foot);
      endEl.replaceChildren(...kids);
    };
    const drawEnd = (v) => {
      if (!endEl) return;
      const ended = !!v && AO.ended(v) && v.agent !== false;
      endShown = ended;
      endEl.classList.toggle("hidden", !ended || endAt === null);  // drawn once its one read has answered
      // in the pane's place when the pane is gone: nothing of the terminal is drawn under it
      if (wrapEl) wrapEl.classList.toggle("hidden", ended && (paneGone || AO.paneIsGone(v)));
      if (!ended) { endFor = null; return; }
      if (dropShown) drawDrop(false);
      if (endFor !== v.state) {  // the ending drawn: read it once, never again until another ending is drawn
        endFor = v.state; endGot = null; endAt = null;
        AO.endRead(id).then((j) => {
          endGot = j; endAt = Date.now();
          if (endShown) { endEl.classList.remove("hidden"); endPaint(lastV || v); }
        });
      }
      if (endAt !== null) endPaint(v);
    };
    const drawDrop = (on) => {
      if (on && endShown) on = false;  // the ending card stands: the disconnect card is never drawn
      if (!dropEl || (!on && !dropShown)) return;
      dropShown = on;
      dropEl.classList.toggle("hidden", !on);
      if (!on) return;
      const c = AO.dropCard(AO.dropHeld(id), id, s.team || "", Date.now());
      const node = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
      const head = node("div", "dchead");
      // §4.5 *On the home screen* (TD-1299): a phone's first suspect, said first
      head.append(node("b", "", "Is Tailscale on? Disconnected — reconnecting"), node("span", "dim", "the spend this page last held"));
      const kids = [head];
      const fig = (says, word) => {
        const span = node("span", "dcfig");
        if (!says) { span.append(node("span", "dim", "no reading"), ` ${word}`); return span; }
        const tok = node("span", "", says.tok); tok.title = says.kinds;
        span.append(says.money, node("span", "dim", " · "), tok, ` ${word}`);
        return span;
      };
      for (const r of c.rows) {
        const val = node("div", "dcval");
        val.append(fig(r.day, "today"), node("span", "dim", " · "), fig(r.week, "this week"));
        kids.push(node("div", "dclab", r.label), val);
      }
      const wins = node("div", "dcwin");
      for (const w of c.windows) wins.append(node("span", "", w));
      if (c.windows.length) kids.push(wins);
      kids.push(node("div", "dcfoot dim", c.asof ? `as of ${c.asof}` : "as of — no reading"));
      dropEl.replaceChildren(...kids);
    };
    const drawMark = () => {
      if (softEl) softEl.classList.toggle("dim", !(ws && ws.readyState === 1) || readOnly);
      if (!markEl) return;
      const m = AO.termMark(mk, Date.now());
      markEl.classList.toggle("hidden", !m);
      if (m && (markEl.textContent !== m.text || markEl.title !== m.title)) { markEl.textContent = m.text; markEl.title = m.title; }
      if (!!(m && m.kind === "reconnecting") !== dropShown) drawDrop(!!(m && m.kind === "reconnecting"));
    };
    AO.focusUsage = () => AO.dropUsage(id);
    setInterval(drawMark, 1000);
    // design §4.5 *Focus watches* (TD-096): an unattended session's attach is read-only. The server
    // decides and drops the keys (§4.6); the page learns it from the attach's first frame and only
    // says so — `mode` is the record's as last seen, and a change to it re-attaches.
    let readOnly = false, mode = !!s.unattended, hinted = 0;
    // a press on a Prompts row goes to this window's terminal socket (§4.6 *A jump to a prompt*); one not
    // open is a miss at the page
    const jumper = AO.jumper((ops) => !!(ws && ws.readyState === 1) && (ws.send(JSON.stringify({ jump: ops })), true));
    const roLine = document.getElementById("termro");
    // The pane is gone for good: end the terminal and stop reconnecting. The events push says so
    // before any reconnect could, and the server's 4404 says so too (TD-029).
    function endTerm(text) {
      paneGone = true;
      jumper.closed();
      if (fitWait) fitEnd();
      if (ws) { try { ws.onclose = null; ws.close(); } catch (e) { /* already closing */ } }
      mk.retryAt = null; mk.open = false; drawMark();
      if (softEl) softEl.classList.add("hidden");  // no terminal, no keys
      if (text) term.write(`\r\n\x1b[90m[shiftlead] ${text}\x1b[0m\r\n`);
    }
    function openTerm() {
      if (paneGone) return;
      readOnly = false;  // until this attach says otherwise, in its first frame
      if (roLine) roLine.classList.add("hidden");
      // no grid on the address: the bridge opens at the window's and says so in its `grid` frame (§4.6, TD-1919)
      ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/term/${encodeURIComponent(id)}`);
      ws.binaryType = "arraybuffer";
      const sock = ws;  // this attach's own socket: a frame is credited to the socket it came on
      ws.onopen = () => {
        mk.open = true; mk.lastByte = Date.now(); tlog("open"); drawMark();
        AO.dropRead(id, s.team || "");  // the disconnect card's reading, at load and at each reconnect
        if (pathLinks) pathLinks.clear();  // a re-attach asks the host again (TD-501)
      };
      // The backoff resets on pane output, never on open (TD-029): a connection the server accepts
      // and then ends is not a working terminal, and resetting there retried twice a second forever.
      ws.onmessage = (m) => {
        if (typeof m.data === "string" && m.data.startsWith("{")) {
          // The attach's own word, not pane output: it does not reset the backoff (TD-029).
          let c = null; try { c = JSON.parse(m.data); } catch (e) { c = null; }
          if (c && "read_only" in c) {
            readOnly = !!c.read_only;
            if (roLine) roLine.classList.toggle("hidden", !readOnly);
            if (readOnly && softEl) softEl.classList.add("hidden");
            drawMark();
            return;
          }
          // a jump's answer (§4.6): the pending press's, never pane output; a landing shows its row at the top of
          // the rows shown and keeps them, a miss ends any keep, and a frame with no press pending does neither
          if (c && "jumped" in c) {
            if (!jumper.frame(c)) return;
            if (c.jumped && Number.isInteger(c.row) && Number.isInteger(c.cursor)) {
              keeper.land(c.row, c.cursor, viewAt().maxStart); shownTop = -1;
            } else keeper.release();
            schedule();
            return;
          }
          // the pane's grid (§4.6, TD-1919): before the first pane byte and whenever the bridge's reading of the
          // window changes; the terminal is resized only by a grid that differs from its own
          if (c && Array.isArray(c.grid)) {
            const [gc, gr] = c.grid.map(Number);
            if (Number.isInteger(gc) && Number.isInteger(gr) && gc > 0 && gr > 0) {
              tlog("grid", [gc, gr]);
              if (gc !== term.cols || gr !== term.rows) term.resize(gc, gr);
              keeper.release(); relayout(); drawFit();
              fitAnswered([gc, gr], sock);
            }
            return;
          }
        }
        const t = Date.now();
        if (mk.lastByte != null && t - mk.lastByte >= AO.TERM_SILENT) tlog(`output after ${Math.floor((t - mk.lastByte) / 1000)}s`);
        mk.lastByte = t; bytesSince = true;
        if (mk.retryAt != null) { mk.retryAt = null; drawMark(); }
        delay = 500; term.write(typeof m.data === "string" ? m.data : new Uint8Array(m.data));
      };
      let opened = false;
      ws.addEventListener("open", () => { opened = true; });
      ws.onclose = (e) => {
        jumper.closed();
        if (fitWait) fitEnd();  // a closed socket cancels a waiting fit (§4.6)
        if (paneGone) return;  // the push already ended it
        // …and a pane the page's latest view knows is gone writes no retry line (TD-964, TD-1405): the banner says it
        if (AO.paneIsGone(lastV)) { endTerm(""); return; }
        mk.open = false; drawMark();
        tlog("closed", e.code, e.reason || "");
        // The rule is `AO.termClose` (above), so a test can reach it; this is what acts on it.
        const v = AO.termClose(e.code, opened, delay, e.reason);
        if (v.final) { endTerm(v.why); return; }
        term.write(`\r\n\x1b[90m[shiftlead] terminal ${v.why} — retrying in ${Math.round(delay / 1000) || 1}s\x1b[0m\r\n`);
        if (mk.retryAt == null) mk.retryAt = Date.now();  // held across retries until a pane byte
        retry = setTimeout(openTerm, delay); delay = v.delay;
      };
    }
    // iOS drops the socket whenever it suspends the page (§4.5 *On the home screen*, TD-1299): back in view, or back
    // online, a closed attach dials at once rather than wait out its backoff; one still open or closing is left be
    const revive = () => {
      if (paneGone || document.visibilityState === "hidden" || (ws && ws.readyState !== 3)) return;
      clearTimeout(retry); retry = null; delay = 500; openTerm();
    };
    document.addEventListener("visibilitychange", revive);
    window.addEventListener("online", revive);
    // A mode change seen in the feed: end this attach without the retry path and open a new one,
    // which reads the mode afresh (§4.6).
    function reattach() {
      if (paneGone) return;
      jumper.closed();
      if (fitWait) fitEnd();  // its socket closes: a closed socket cancels a waiting fit (§4.6)
      if (ws) { try { ws.onclose = null; ws.close(); } catch (e) { /* already closing */ } }
      delay = 500; openTerm();
    }
    if (AO.paneIsGone(s)) { paneGone = true; term.write("\x1b[90m[shiftlead] this session's pane is gone (see the banner).\x1b[0m\r\n"); }
    else openTerm();
    // the key bar's **ctrl** (TD-1300): the next key — the bar's own, which `term.input` brings here, or the phone's
    // keyboard's — goes as its control byte
    const ctrl = AO.ctrlLatch();
    let drawCtrl = () => {};
    term.onData((d) => {
      if (!ws || ws.readyState !== 1) return;
      // A read-only attach drops every key, server-side (the wheel is a scroll message, below);
      // the page only spares the round trip.
      if (readOnly) return;
      if (ctrl.state() !== "off") { d = ctrl.apply(d); drawCtrl(); }
      ws.send(d);
    });
    // ...and says why nothing happened, on a key the person pressed: `onData` also carries xterm's
    // own replies to the pane's queries, which fired the toast on load (TD-296 #11).
    term.onKey(() => {
      if (readOnly && Date.now() - hinted > 5000) { hinted = Date.now(); AO.toast("watching: the terminal is read-only — Take over to type"); }
    });
    // Copy / paste: Ctrl+C with a selection copies (no ^C), Ctrl+Shift+C copies, Ctrl+Shift+V and
    // right-click paste; the header buttons do the same for discoverability. Clipboard access
    // needs a secure context (https or localhost) — ssh -L to 127.0.0.1 qualifies.
    // A copy carries §4.6's notes (TD-1267): `edge` comes from a release alone, and whether the header draws
    // **Transcript** is read at the copy, from `#ftranscript` (absent counts as hidden).
    const copyState = { firstFree: true };
    const hasTranscript = () => { const tr = $("#ftranscript"); return !!tr && !tr.classList.contains("hidden"); };
    const copySel = (edge) => {
      const t = term.getSelection();
      if (t) AO.copyWith({ text: t, edge, transcript: hasTranscript(), state: copyState, toast: AO.toast,
        write: (x) => navigator.clipboard.writeText(x) });
      return !!t;
    };
    // A screenshot (a file and no text) takes the attach road whether or not the composer is open, and
    // its path is pasted here — a bracketed paste, so it lands in the tool's input unsent (TD-479)
    let attachFiles = null;
    const live = () => ws && ws.readyState === 1;
    const pasteText = (t) => { if (live()) { keeper.release(); schedule(); term.paste(t); } };
    const pasteFile = (f) => attachFiles && attachFiles([f], (path) => { if (live()) term.paste(path); });
    // the menu's Paste and right-click have no paste event: they read the clipboard by script
    const pasteClip = () => {
      if (readOnly) { AO.toast("watching: paste is off — Take over to type"); return; }
      AO.clipPaste(navigator.clipboard, { text: pasteText, file: pasteFile, toast: AO.toast });
    };
    // the keys' paste: the browser's own event, read where it lands (TD-523)
    AO.wireTermPaste($("#term"), { readOnly: () => readOnly, text: pasteText, file: pasteFile, toast: AO.toast });
    term.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown") return true;
      if (e.ctrlKey && e.shiftKey && (e.key === "C" || e.key === "c")) { copySel(); return false; }
      if (e.ctrlKey && !e.shiftKey && (e.key === "c" || e.key === "C") && term.hasSelection()) { copySel(); term.clearSelection(); return false; }
      // Plain Ctrl+V pastes too, as Ctrl+Shift+V and Shift+Insert do: passed through, Claude Code
      // reads ^V as "paste an image from the clipboard", which over ssh only produces a "try scp"
      // message (first-use finding). The paste itself is the browser's event (`AO.wireTermPaste`).
      if (AO.pasteKey(e)) return false;
      if (e.shiftKey && (e.key === "PageUp" || e.key === "PageDown")) { pageMove(e.key === "PageUp" ? -1 : 1); return false; }
      // a typed key passed on to the pane ends the view's keep (§4.6); a modifier alone types nothing
      if (!["Shift", "Control", "Alt", "Meta"].includes(e.key)) { keeper.release(); schedule(); }
      return true;
    });
    // A long press fires `contextmenu` too, and it is no right-click (§4.6 *A touch does not select*,
    // TD-989): the browser's menu is still prevented, but a paste follows only a mouse's or a pen's. The
    // last `pointerdown` on the terminal says which, each replacing the last (a hybrid device's mouse after a
    // touch right-clicks as before); pointer events fire for a touch whose `touchstart` is prevented.
    let touchPointer = false;
    $("#term").addEventListener("pointerdown", (e) => { touchPointer = e.pointerType === "touch"; }, { capture: true });
    $("#term").addEventListener("contextmenu", (e) => { e.preventDefault(); if (!touchPointer) pasteClip(); });
    $("#tcopy").addEventListener("click", () => { if (!copySel()) AO.toast("select text in the terminal first (drag; Shift+click grows it)"); });
    // The wheel scrolls tmux's history (§4.6, TD-174): caught before xterm.js sees it — with no
    // mouse tracking it would turn a notch into arrow keys for the pane — and sent as lines, the
    // notches of one animation frame in one message. A read-only attach passes it, as every scroll.
    let wheelAcc = 0, wheelFrame = 0;
    let touch = null;  // the finger on the terminal, below
    // The view moves within the grid first (§4.6, TD-1919): `n` rows, negative upward; only the rest goes to tmux as
    // `scroll`, so the lines scrolled pass through the rows shown
    const sendScroll = (r) => { if (r && ws && ws.readyState === 1) ws.send(JSON.stringify({ scroll: r.dir, lines: r.lines })); };
    const rowsMove = (n) => { sendScroll(keeper.move(n, viewAt().auto)); schedule(); };
    // a page: the box's rows less one while the box is shorter than the grid, else tmux's own page of the pane's height
    const pageMove = (sign) => {
      const v = viewAt(), page = AO.pageRows(v.shown, term.rows);
      if (page !== null) { rowsMove(sign * page); return; }
      if (sign < 0 && !keeper.keeping()) keeper.move(-1, v.auto);  // a sent scroll starts the keep, as the wheel's
      if (ws && ws.readyState === 1) ws.send(JSON.stringify({ scroll: sign < 0 ? "up" : "down" }));
      schedule();
    };
    // a touch's travel not yet taken goes into the accumulator first: one step per frame, and one at its end
    const touchTake = () => {
      if (!touch || !touch.scrolling) return;
      const { add, sent } = AO.touchStep(touch.total, touch.sent);
      touch.sent = sent;
      wheelAcc -= add / cellH();
    };
    const scrollFrame = () => {
      if (wheelFrame) return;
      wheelFrame = requestAnimationFrame(() => {
        wheelFrame = 0;
        touchTake();
        const { msg, rest } = AO.wheelStep(wheelAcc);
        wheelAcc = rest;
        if (msg) rowsMove(msg.scroll === "up" ? -msg.lines : msg.lines);
      });
    };
    $("#term").addEventListener("wheel", (e) => {
      e.preventDefault(); e.stopPropagation();
      // sideways (Shift, or more sideways than vertical travel) moves the box and sends no `scroll` (§4.6, TD-1919)
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
        boxEl.scrollLeft += d * (e.deltaMode === 1 ? cellW() : e.deltaMode === 2 ? boxEl.clientWidth : 1);
        return;
      }
      const v = viewAt(), page = AO.pageRows(v.shown, term.rows) || v.shown;
      wheelAcc += e.deltaMode === 1 ? e.deltaY : e.deltaMode === 2 ? e.deltaY * page : e.deltaY / cellH();
      scrollFrame();
    }, { capture: true, passive: false });
    // A finger's drag scrolls it too (§4.6, TD-989): a touch screen sends no `wheel`, so a one-finger touch's
    // vertical travel becomes the wheel's message, caught in the capture phase before xterm.js's own touch
    // listeners. Under the slop it stays the browser's tap (it focuses the terminal); past it the touch is a
    // scroll until it lifts, its default prevented so no tap or emulated mouse follows. Two fingers put down
    // together are the browser's (a pinch); a second finger joining a scroll ends it, and the touch is inert
    // (`dead`) until every finger lifts. `touch-action: pinch-zoom` (app.css) keeps the page from scrolling.
    const termEl = $("#term");
    // the held link press (TD-1299), read by these same listeners: the hover is a `mousemove` on xterm.js's screen
    // element at the finger's point — never a button, so no focus, selection or mouse report
    const screenOf = () => termEl.querySelector(".xterm-screen");
    const press = AO.linkTouch(rec, {
      hover: (x, y) => { const sc = screenOf(); if (sc) sc.dispatchEvent(new MouseEvent("mousemove", { clientX: x, clientY: y, bubbles: true })); },
      leave: () => { const sc = screenOf(); if (sc) sc.dispatchEvent(new MouseEvent("mouseleave", { bubbles: false })); },
      narrow: () => phone.narrow(), now: () => Date.now(),
      tracking: () => !!(term.modes && term.modes.mouseTrackingMode === "any"),
    });
    // the fingers counted are the terminal's (`targetTouches`): one resting elsewhere on the page is not a
    // second finger, and its lift, which the terminal never hears, cannot leave the touch inert
    termEl.addEventListener("touchstart", (e) => {
      press.start(e);
      if (touch && touch.dead && e.targetTouches.length > 1) { if (touch.scrolled) e.preventDefault(); return; }
      if (e.targetTouches.length !== 1) {
        if (touch && touch.scrolling) { touchTake(); scrollFrame(); e.preventDefault(); }
        touch = { dead: true, scrolled: !!(touch && touch.scrolling) };
        return;
      }
      const t = e.targetTouches[0];
      touch = { id: t.identifier, x0: t.clientX, y0: t.clientY, left0: boxEl.scrollLeft, axis: null, total: 0, sent: 0, scrolling: false, dead: false };
    }, { capture: true, passive: false });
    termEl.addEventListener("touchmove", (e) => {
      press.move(e);
      if (!touch) return;
      if (touch.dead) { if (touch.scrolled) e.preventDefault(); return; }
      const t = Array.from(e.targetTouches).find((x) => x.identifier === touch.id);
      if (!t) return;
      // locked to the axis it first travels 10 px on (§4.6, TD-1919): sideways moves the box, as a wheel's sideways
      if (!touch.axis) touch.axis = AO.touchAxis(t.clientX - touch.x0, t.clientY - touch.y0);
      if (touch.axis === "x") {
        e.preventDefault(); e.stopPropagation();
        boxEl.scrollLeft = touch.left0 - (t.clientX - touch.x0);
        return;
      }
      touch.total = t.clientY - touch.y0;
      if (!touch.scrolling && touch.axis === "y") touch.scrolling = true;
      if (!touch.scrolling) return;
      e.preventDefault(); e.stopPropagation();
      scrollFrame();
    }, { capture: true, passive: false });
    const touchEnd = (e) => {
      if (e.type === "touchcancel") press.cancel(); else if (e.targetTouches.length === 0) press.end(e);
      if (!touch) return;
      if ((touch.scrolling || touch.scrolled || touch.axis === "x") && e.cancelable) e.preventDefault();
      if (!touch.dead && touch.scrolling) { touchTake(); scrollFrame(); }
      if (e.targetTouches.length === 0) touch = null;
      else if (!touch.dead) touch = { dead: true, scrolled: touch.scrolling };
    };
    termEl.addEventListener("touchend", touchEnd, { capture: true, passive: false });
    termEl.addEventListener("touchcancel", touchEnd, { capture: true, passive: false });
    // **A pinch** (§4.5a *a pinch*, TD-1301): on a phone two fingers on the terminal set its font size, drawn as they
    // move and kept when they lift, with a passing note of the size and the pane's columns (the grid is the pane's,
    // TD-1919; TD-1948 rewrites the note). Its own listeners beside TD-986's: a second finger already ends a scroll there.
    // The two-finger `touchmove`'s default is prevented here, which is what stops iOS Safari zooming the page.
    let pinch = null;
    const span = (e) => { const [a, b] = e.targetTouches; return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1; };
    termEl.addEventListener("touchstart", (e) => {
      if (!phone.narrow() || e.targetTouches.length !== 2) return;
      pinch = { d0: span(e), size0: term.options.fontSize, size: term.options.fontSize };
      e.preventDefault();
    }, { capture: true, passive: false });
    termEl.addEventListener("touchmove", (e) => {
      if (!pinch) return;
      e.preventDefault();
      if (e.targetTouches.length < 2) return;
      const size = AO.pinchClamp(pinch.size0 * span(e) / pinch.d0);
      if (size != null && size !== pinch.size) { pinch.size = size; term.options.fontSize = size; AO.TERM_OPTS.fontSize = size; }
    }, { capture: true, passive: false });
    const pinchEnd = (e) => {
      if (!pinch || e.targetTouches.length >= 2) return;
      const { size } = pinch;
      pinch = null;
      AO.pinchKeep(size);
      relayout();  // the grid stays the pane's: the size changes how many of its columns the box shows
      pinchNote(AO.pinchSays(size, AO.boxGrid(), term.cols));
    };
    termEl.addEventListener("touchend", pinchEnd, { capture: true, passive: false });
    termEl.addEventListener("touchcancel", pinchEnd, { capture: true, passive: false });
    let noteTimer = null;
    const pinchNote = (text) => {
      const w = $("#termwrap"); if (!w) return;
      let n = $(".pinchnote", w);
      if (!n) { n = document.createElement("div"); n.className = "pinchnote"; n.setAttribute("role", "status"); w.appendChild(n); }
      n.textContent = text; n.classList.remove("hidden");
      clearTimeout(noteTimer); noteTimer = setTimeout(() => n.classList.add("hidden"), 1800);
    };
    // The soft-key row (§4.5a **Focus pane: soft-key row**, TD-990): a press types the key's bytes through the
    // terminal, as xterm.js's own keys do (`onData`, the socket), and moves no focus, so the phone's keyboard
    // stays as it is. The pointer is captured, so its `pointerup` reaches the key whatever it is, and the key is
    // sent only when that `pointerup` is still over it; a pan of the row ends in `pointercancel` and sends nothing.
    // **The key bar** (§4.5a *soft-key row*, TD-1300): esc, tab, ⇧tab and ↵ — and a digit on the digit page — are sent
    // on `pointerup` while the finger is still on the key; **ctrl** latches on a tap and locks on a 500 ms press; **1–9**
    // and **‹** flip the page; **⌄** blurs the terminal so the phone's keyboard goes; **the drag pad** keeps its pointer
    // and sends arrows from its slide, with no test at `pointerup`. Nothing moves focus.
    if (softEl) {
      const keyOf = (e) => e.target.closest && e.target.closest("button[data-key], button[data-ctrl], button[data-page], button[data-blur]");
      const padEl = $("button[data-pad]", softEl), ctrlEl = $("button[data-ctrl]", softEl);
      const up = (k) => k && k.classList.remove("down");
      drawCtrl = () => {
        if (!ctrlEl) return;
        const st = ctrl.state();
        ctrlEl.classList.toggle("on", st !== "off"); ctrlEl.classList.toggle("lock", st === "locked");
        ctrlEl.setAttribute("aria-pressed", st === "off" ? "false" : "true");
      };
      const typeKey = (name) => {
        if (!live() || readOnly) return;  // read at the press: the dim is only what it looks like
        const bytes = AO.softKey(name, !!term.modes.applicationCursorKeysMode);
        if (bytes) term.input(bytes, true);
      };
      const pad = AO.dragPad(typeKey);
      let held = null;  // ctrl's 500 ms
      softEl.addEventListener("pointerdown", (e) => {
        const p = e.target.closest && e.target.closest("button[data-pad]");
        const k = p || keyOf(e); if (!k) return;
        e.preventDefault();
        let captured = true;
        try { k.setPointerCapture(e.pointerId); } catch (_) { captured = false; /* a pointer already gone */ }
        // the pad repeats only while it holds its pointer: one it could not capture is never armed, since its lift
        // could land elsewhere and never stop the repeat
        if (p) { if (captured) { k.classList.add("down"); pad.down(e.clientX, e.clientY); } return; }
        k.classList.add("down");
        if (k === ctrlEl) { clearTimeout(held); held = setTimeout(() => { held = "fired"; ctrl.hold(); drawCtrl(); }, AO.CTRL_HOLD); }
      });
      if (padEl) {
        padEl.addEventListener("pointermove", (e) => pad.move(e.clientX, e.clientY));
        const lift = () => { pad.up(); up(padEl); };
        for (const k of ["pointerup", "pointercancel", "lostpointercapture"]) padEl.addEventListener(k, lift);
        // …and any lift on the page stops it, whatever held the pointer
        for (const k of ["pointerup", "pointercancel"]) document.addEventListener(k, () => pad.up(), true);
      }
      // WebKit moves focus on the emulated mousedown a prevented pointerdown does not stop
      softEl.addEventListener("mousedown", (e) => { if (keyOf(e) || e.target.closest("button[data-pad]")) e.preventDefault(); });
      softEl.addEventListener("pointerup", (e) => {
        const k = keyOf(e); if (!k) return;
        up(k);
        const fired = k === ctrlEl && held === "fired";
        if (k === ctrlEl) { clearTimeout(held); held = null; }
        const at = document.elementFromPoint(e.clientX, e.clientY);
        if (!at || at.closest("button") !== k) return;
        if (k === ctrlEl) { if (!fired) { ctrl.tap(); drawCtrl(); } return; }
        if (k.dataset.page) { AO.softPage(softEl, k.dataset.page); return; }
        if ("blur" in k.dataset) return;  // ⌄ acts on its click, below
        typeKey(k.dataset.key);
      });
      // ⌄ on its `click`, the touch's last event: blurred at `pointerup`, the bars move under the finger and the click
      // that follows lands on ⌨, which focuses the terminal again
      const blurEl = $("button[data-blur]", softEl);
      if (blurEl) blurEl.addEventListener("click", () => term.blur());
      softEl.addEventListener("pointercancel", (e) => { const k = keyOf(e); up(k); if (k === ctrlEl) { clearTimeout(held); held = null; } });
      softEl.addEventListener("lostpointercapture", (e) => up(keyOf(e)));
    }
    // Copy on select (§4.5a, TD-174): the person's, in settings.yml, on by default. A selection ended —
    // the mouse released, which a Shift+click is too — is copied when it is on, and says so with
    // Copy's own toast, *copied* or *clipboard blocked* (TD-273: a silent copy could not be told from
    // a selection); Ctrl+C and Copy are unchanged either way. It needs the secure context the clipboard needs.
    // A drag held past the screen's top or bottom (§4.6 *A selection is one screen*, TD-1267) marks its edge
    // (`AO.edgeMark`); the release reads the mark, and draws the edge's note when the selection then touches that
    // row — on the copy's toast, or alone, not green, when copy on select is off or disabled.
    const cos = $("#tcopysel");
    let selMoved = false, mark = null;
    term.onSelectionChange(() => { selMoved = true; });
    $("#term").addEventListener("mousedown", (e) => {
      mark = AO.edgeMark(mark, AO.pressEvent(e)).mark;
    }, { capture: true });
    document.addEventListener("mousemove", (e) => {
      if (!mark || !mark.drag) return;
      // the rows shown: the box's edge where it is shorter than the grid, else the screen's (§4.6, TD-1919)
      const scr = shownRows() < term.rows ? boxEl : document.querySelector("#term .xterm-screen");
      if (scr) mark = AO.edgeMark(mark, { type: "move", edge: AO.pastEdge(e.clientY, scr.getBoundingClientRect(), cellH()) }).mark;
    });
    document.addEventListener("mouseup", () => {  // the page's: a drag may end outside the pane
      const moved = selMoved;
      selMoved = false;
      const up = AO.edgeMark(mark, { type: "up", moved });
      mark = up.mark;
      if (!moved) return;
      const t = term.getSelection(), pos = t && term.getSelectionPosition();
      const r = AO.releaseAct({ fire: up.fire, pos, rows: term.rows, copyOn: !!(cos && cos.checked && !cos.disabled), text: t });
      if (r.act === "copy") copySel(r.edge);
      else if (r.act === "note") AO.toast(AO.copyNote({ edge: r.edge, transcript: hasTranscript() }), false, undefined, undefined, undefined, 7000);
    });
    if (cos) {
      if (!window.isSecureContext) {
        cos.disabled = true;
        cos.closest("label").classList.add("off");
        cos.closest("label").title = "copy on select needs a secure context (https or localhost), as Copy does";
      }
      cos.addEventListener("change", () => AO.setCopyOnSelect(cos));
    }
    $("#tpaste").addEventListener("click", pasteClip);
    // No box change sizes the grid (§4.6, TD-1919): the put away, the phone's keyboard, a turn, a pinch and the sheets
    // send nothing. A box change sets the vertical view again and ends any keep.
    // It keeps the phone's pixels (`keepBox`) and a waiting coarse-pointer fit's (`fitRekeep`, TD-1948).
    new ResizeObserver(() => { keeper.release(); schedule(); keepBox(); fitRekeep(); drawFit(); }).observe(boxEl);
    toTerm();
    // *The keyboard is up for the terminal* is the terminal's focus, never a guess from the viewport: the input bar
    // goes while it has it (TD-1299)
    const pageEl = $(".page.focus");
    if (term.textarea) {
      term.textarea.addEventListener("focusin", () => pageEl.classList.add("kbdup"));
      term.textarea.addEventListener("focusout", () => pageEl.classList.remove("kbdup"));
    }

    const compose = $("#compose");
    // design §4.5a *Focus composer* **the bar** (TD-491, built by TD-500): folded, the composer opens over
    // the terminal's foot and folds back on Esc and on Send; `open` (person.composer) has no bar
    const cbar = $("#composerbar") ? AO.wireComposerBar({
      bar: $("#composerbar"), text: $("#cbtext"), send: $("#cbsend"), composer: $("#composer"), compose,
      sendBtn: $("#send"), hint: $("#composehint"), term, toTerm,
    }) : null;
    // **the composer as a sheet** on a phone (§4.5a *the input bar · ⌨*, TD-1299): from under the strip down, over
    // the terminal; ✕, Esc and a Send that empties it close it with its draft kept, and give no focus to the terminal
    const composerEl = $("#composer");
    const openSheetComposer = () => {
      phone.show(composerEl, "nopen");  // drawn first: a box that is not drawn takes no focus
      if (cbar) cbar.open(); else compose.focus();
    };
    const closeComposer = () => { if (composerEl.classList.contains("nopen")) phone.close(); else if (cbar) cbar.fold(); else toTerm(); };
    phone.closed((el) => { if (el !== composerEl) return; if (cbar && !cbar.folded()) cbar.fold(); compose.blur(); });
    const csx = $("#csheetx"); if (csx) csx.addEventListener("click", closeComposer);
    const cbt = $("#cbtext"); if (cbt) cbt.addEventListener("click", () => { if (phone.narrow()) openSheetComposer(); });
    // **the input bar**: its field opens the composer's sheet (Message on an unattended record); ⌨ focuses the terminal
    const ask = $("#fask");
    if (ask) ask.addEventListener("click", () => {
      if (ask.dataset.mode === "message") { const m = $("#fmessage"); if (m) m.click(); return; }
      openSheetComposer();
    });
    const kbd = $("#fkbd");
    if (kbd) kbd.addEventListener("click", () => term.focus());
    const drawAsk = (v) => {
      if (!ask) return;
      const msg = !!(v && v.unattended), off = !msg && !!compose.disabled;
      ask.dataset.mode = msg ? "message" : "";
      ask.textContent = msg ? ask.dataset.message : AO.barText(compose.value, off ? $("#composehint").textContent || "nothing can be sent now" : "", ask.dataset.invite);
      ask.classList.toggle("draft", !msg && !off && !!compose.value.trim());
      ask.classList.toggle("off", off);
    };
    let lastV = s;
    // **Fit to window** (§4.6 *Fit to window*, §4.5a, TD-1919, TD-1948): the box's grid (`AO.boxGrid()`) sent as
    // `{fit}` once the pane is quiet (`AO.fitStep`, read each quarter second while it waits, and on a `grid` frame);
    // a record with no agent fits at once. While it waits the item reads **Cancel fit** and the terminal mark
    // *fitting when idle…*; a press on Cancel fit, a closed socket, a reload, a turn of the phone or a crossing of
    // the narrow query ends it. On the wide layout's own Focus (not a phone, not a Pop out) the grid is also written
    // as `person.terminal.grid`, once the first `grid` frame on that socket equal to it answers within ten seconds.
    // Not drawn on an ended record, nor on the wide layout (unless it waits) when the box's grid is the pane's,
    // tested as *more ▾* opens and on a `grid` frame while it is open; a phone draws it in the sheet on every live
    // record with a terminal. Drawn on a read-only Focus, since it types nothing. On a phone, or a wide page on a
    // coarse pointer, a press first blurs and holds (`AO.holdStep`): the phone's fit divides the pixels it kept, the
    // coarse-pointer wide page's those its own hold kept, kept again on every box change while it waits.
    const fitEl = $("#tfit");
    const fitLabel = fitEl ? fitEl.textContent : "";
    let fitWait = null, fitTick = null, fitAnswer = null;
    const fitOwn = () => !phone.narrow() && !popped && !document.body.classList.contains("popped");
    const coarse = () => !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches);
    const vvp = window.visualViewport;
    const vScale = () => (vvp ? vvp.scale : 1);
    function drawFit() {
      if (!fitEl) return;
      const g = AO.boxGrid(), v = lastV || s, pane = [term.cols, term.rows];
      fitEl.textContent = fitWait ? "Cancel fit" : fitLabel;
      fitEl.title = AO.fitTitle(pane, g);
      fitEl.classList.toggle("hidden", !fitWait && (paneGone || AO.ended(v)
        || (!phone.narrow() && (!g || AO.sameGrid(g, pane)))));
    }
    function fitEnd(note) {
      fitWait = null; clearInterval(fitTick); fitTick = null;
      mk.fitting = false; drawMark(); drawFit();
      if (note) AO.toast(note);
    }
    // the grid a waiting fit sends: the coarse-pointer wide page's own pixels, else the helper's
    const fitBox = () => (fitWait && fitWait.px ? gridOfPx(fitWait.px) : AO.boxGrid());
    function fitRun() {
      if (!fitWait) return;
      const step = AO.fitStep(fitWait, {
        v: lastV || s, lastByte: mk.lastByte, now: Date.now(), hidden: document.hidden,
        box: fitBox(), pane: [term.cols, term.rows],
      });
      if (step.do === "wait") return;
      if (step.do === "end") { fitEnd(step.note); return; }
      if (!(ws && ws.readyState === 1)) { fitEnd(); return; }  // the socket closed under it: a closed socket cancels
      tlog("fit", step.grid);
      ws.send(JSON.stringify({ fit: step.grid }));
      // the setting is the wide layout's own: written only once the bridge's answer on this socket says so
      if (fitOwn()) {
        clearTimeout(fitAnswer && fitAnswer.timer);
        const at = ws;
        fitAnswer = { grid: step.grid, ws: at, timer: setTimeout(() => { if (fitAnswer && fitAnswer.ws === at) { fitAnswer = null; AO.toast("not fitted"); } }, AO.FIT_ANSWER) };
      }
      fitEnd();
    }
    // the bridge's `grid` frame: the first on the fit's socket equal to the grid sent writes it as the setting
    function fitAnswered(grid, sock) {
      if (fitWait) fitRun();  // a box that became the pane's ends the wait quietly
      if (!fitAnswer || fitAnswer.ws !== sock || !AO.sameGrid(grid, fitAnswer.grid)) return;
      clearTimeout(fitAnswer.timer); fitAnswer = null;
      fetch("/api/settings/person", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ terminal: { grid } }),
      }).then(async (r) => {
        if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      }).catch((e) => AO.toast(`fitted, but not kept for later sessions: ${e.message}`));
    }
    // the press measured: the equal test and the bounds, then the quiet wait (`px` the coarse-pointer wide page's)
    // a coarse-pointer wide page's waiting fit keeps its pixels again on every box change with nothing editable
    // focused and no sheet open: its send divides them by the current cell however the keyboard stands by then
    function fitRekeep() {
      if (!fitWait || !fitWait.px || phone.editing() || phone.opened()) return;
      const p = pxNow(); if (p) fitWait.px = p;
    }
    function fitPress(g, px) {
      if (!g) return;  // no size, or a proposal that is not finite: nothing sent
      if (AO.sameGrid(g, [term.cols, term.rows])) { AO.toast("already this size", true); return; }
      const refused = AO.fitRefused(g);
      if (refused) { AO.toast(refused); return; }
      fitWait = { since: Date.now(), px: px || null };
      mk.fitting = true; drawMark(); drawFit();
      fitTick = setInterval(fitRun, 250);
      fitRun();
    }
    // **the hold** (§4.6 *Fit to window*): from the press until the box's pixels are kept the layout holds; a turn
    // ends it with its note, a hidden page with none, and a press during it is ignored
    function holdEnd(note, keepLayout) {
      if (!fitHold) return;
      cancelAnimationFrame(fitHold.raf); fitHold = null;
      if (!keepLayout) phone.hold(false);
      if (note) AO.toast(note);
    }
    function holdTick(ev) {
      if (!fitHold) return;
      if (document.hidden) { holdEnd(); return; }  // nothing kept, no note
      const r = boxEl.getBoundingClientRect();
      const got = AO.holdStep(fitHold.h, { ev, now: Date.now(), height: r.height, editing: phone.editing(), scale: vScale() });
      if (got.do === "wait") return;
      const wide = fitHold.wide;
      holdEnd(null, true);  // the layout held until the fit is under way, so its own crossing cancels it
      try { fitKept(got, wide); } finally { phone.hold(false); }
    }
    function fitKept(got, wide) {
      let p = got.do === "keep" ? pxNow() : null;
      // the phone's hold keeps the phone's pixels, its fallback the pixels kept before; a coarse-pointer wide page's
      // are this fit's alone, and it keeps none before its hold
      if (!wide) { if (p) kept = p; p = keptNow(); }
      if (!p) { pinchNote(AO.FIT_NO_BOX); return; }
      fitPress(gridOfPx(p), wide ? p : null);
    }
    function holdBegin() {
      const focused = phone.editing(), a = document.activeElement;
      if (focused && a && a.blur) a.blur();
      phone.close();
      phone.hold(true);
      const r = boxEl.getBoundingClientRect();
      fitHold = { h: AO.holdStart(Date.now(), focused, r.height, vScale()), wide: !phone.narrow(), raf: 0 };
      const frame = () => { if (!fitHold) return; holdTick("frame"); if (fitHold) fitHold.raf = requestAnimationFrame(frame); };
      fitHold.raf = requestAnimationFrame(frame);
    }
    if (vvp) vvp.addEventListener("resize", () => holdTick("resize"));
    // a turn of the phone (`screen.orientation`'s `change`, read on a coarse pointer alone; `orientationchange` where
    // it is absent) drops the kept pixels and ends a hold or a waiting fit with its note
    const turned = () => {
      if (!coarse()) return;
      kept = null;  // kept again by the box observer once the turned box is laid out
      if (fitHold) holdEnd(AO.FIT_TURNED);
      if (fitWait) fitEnd(AO.FIT_TURNED);
      drawFit();
    };
    if (window.screen && screen.orientation && screen.orientation.addEventListener) screen.orientation.addEventListener("change", turned);
    else window.addEventListener("orientationchange", turned);
    if (fitEl) {
      const more = fitEl.closest("details");
      if (more) more.addEventListener("toggle", () => { if (more.open) drawFit(); });
      fitEl.addEventListener("click", () => {
        if (more) more.open = false;  // the menu folds on the press, as any menu does
        if (fitHold) return;  // a press while a hold runs is ignored
        if (fitWait) { fitEnd(); return; }  // Cancel fit: measures nothing, sends nothing
        if (phone.narrow() || coarse()) { holdBegin(); return; }  // every press but Cancel fit's measures afresh
        fitPress(AO.boxGrid());
      });
      document.addEventListener("visibilitychange", () => { if (fitHold) holdTick("frame"); fitRun(); });
      drawFit();
    }
    compose.addEventListener("input", () => drawAsk(lastV));
    compose.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeComposer();
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#send").click();
    });
    // The terminal filled to the bar (§4.5a **the bar**): the header's bottom to the bar's top, the 360px
    // floor kept; the popped-out window and the narrow mode keep their own heights. Measured again
    // whenever what stands above it or the bar changes size, never on an open or a fold.
    const wrap = $("#termwrap");
    const fill = () => {
      if (!wrap || !wrap.classList.contains("cfold")) return;
      const bar = $("#composerbar"), barH = bar && !bar.classList.contains("hidden") ? bar.offsetHeight + 10 : 0;
      wrap.style.setProperty("--cbarh", `${barH}px`);  // the open composer takes the bar's place
      // the popped-out window keeps its own height, and the phone's one screen gives the terminal its column (TD-1299)
      if (document.body.classList.contains("popped") || phone.narrow()) { wrap.style.removeProperty("--termh"); return; }
      const softH = parseFloat(wrap.style.getPropertyValue("--softh")) || 0;  // the soft-key row's, unset as 0
      wrap.style.setProperty("--termh", `${AO.termFill(window.innerHeight, $("#term").getBoundingClientRect().top + window.scrollY, barH + softH + 16)}px`);
    };
    if (wrap && wrap.classList.contains("cfold")) {
      const ro = new ResizeObserver(fill);
      for (let el = wrap.previousElementSibling; el; el = el.previousElementSibling) ro.observe(el);
      if ($("#composerbar")) ro.observe($("#composerbar"));
      window.addEventListener("resize", fill);
      fill();
    }
    // a crossing draws the terminal at the size its layout reads: the kept pinch on the phone, the setting off it
    phone.relaid(() => {
      fill();
      const size = AO.termSize(AO.termLook);
      AO.TERM_OPTS.fontSize = size; term.options.fontSize = size;  // this terminal only; no other is this layout's
      relayout();  // the grid stays the pane's
      // it drops the phone's kept pixels too, and cancels a waiting fit (TD-1948)
      kept = null; if (fitWait) fitEnd(AO.FIT_TURNED);  // kept again by the box observer
      drawFit();
    });
    // the soft-key row's height is one variable (`--softh` on the wrap, 0 while it is hidden), which `fill()`
    // adds to the bar's and the composer and a popped-out terminal read; registered folded or not
    if (softEl && wrap) new ResizeObserver(() => { wrap.style.setProperty("--softh", `${softEl.offsetHeight}px`); fill(); }).observe(softEl);
    // the standing banner above it (§4.8a *The UI must not run under a pane*, TD-2456) is `--whoh`, its gap included,
    // which a popped-out terminal's height reads; the tab's `fill()` measures it, the phone's column gives it room
    const whoEl = $("#whonote");
    if (whoEl && wrap) new ResizeObserver(() => wrap.style.setProperty("--whoh", `${whoEl.offsetHeight + 10}px`)).observe(whoEl);
    // the reload-loop banner (§4.5a *every page: reload-loop banner*, TD-2534) is `--reloadh` the same way, 0 while hidden
    const reloadEl = $("#reloadloop");
    if (reloadEl && wrap) new ResizeObserver(() => wrap.style.setProperty("--reloadh", `${reloadEl.offsetHeight ? reloadEl.offsetHeight + 10 : 0}px`)).observe(reloadEl);
    // a draft (§4.5a **Open a session**, TD-219; **the bar**, TD-500): kept in this browser as the person
    // writes it and dropped once it is sent. The Add entry form's is opened on load, filled, focused and
    // not sent; one the person folded waits on the bar, named there
    const draft = (() => { try { return localStorage.getItem(AO.draftKey(id)); } catch (_) { return null; } })();
    const handed = (() => { try { const v = sessionStorage.getItem("ao.draft.open") === id; if (v) sessionStorage.removeItem("ao.draft.open"); return v; } catch (_) { return false; } })();
    if (draft !== null && !compose.value) {
      compose.value = draft;
      if (!cbar || handed) { if (cbar) cbar.open(); compose.focus(); } else cbar.redraw();
    }
    compose.addEventListener("input", () => { try { if (compose.value) localStorage.setItem(AO.draftKey(id), compose.value); else localStorage.removeItem(AO.draftKey(id)); } catch (_) { /* no storage */ } });
    // **One press, one send** (§4.5a *Focus composer* **Send**, TD-806): the press's key and the text it
    // sent are held until the send answers; the box keeps what was typed since, and the bar folds only
    // once the box is empty
    const sender = AO.wireComposerSend({
      sendBtn: $("#send"), compose, hint: $("#composehint"),
      post: (body) => act(id, "send", body),
      draft: (v) => { try { if (v) localStorage.setItem(AO.draftKey(id), v); else localStorage.removeItem(AO.draftKey(id)); } catch (_) { /* no storage */ } },
      sent: (empty) => { if (empty) closeComposer(); },
      fail: (e) => banner(`Send failed: ${e.message}`),
      redraw: () => { if (cbar) cbar.redraw(); },
    });
    // design §4.5a *Focus composer* **pinned prompts** (§4.5 *Saved prompts*, TD-3248): a press is **Send** with
    // the body the chip was drawn with — the same `send`, its confirmation and its refusals — and Shift+press, or a
    // long press on a touch screen, puts it in the composer instead (`AO.insertSaved`). The text is the person's own
    // file, carried on the chip. Each press carries its own key, and the chip is disabled until its send answers;
    // the composer's box is not touched (TD-806). The bar's **+n ▾** items are chips too, the menu shut by a press.
    const unfoldComposer = () => {
      if (phone.narrow()) { if (!composerEl.classList.contains("nopen")) openSheetComposer(); }
      else if (cbar && cbar.folded()) cbar.open();
    };
    const insertSaved = (body) => AO.insertSaved(compose, body, unfoldComposer);
    const wirePins = (root) => $$(".pinchip", root).forEach((b) => AO.wireChip(b, {
      compose, post: (body) => act(id, "send", body), insert: insertSaved,
      sent: () => { if (phone.narrow()) closeComposer(); else term.focus(); },
      closed: () => banner($("#composehint").textContent || "nothing can be sent now"),
      fail: (err) => banner(`Send failed: ${err.message}`),
    }));
    wirePins(document);
    const pinMore = $("#pinmore");
    if (pinMore) pinMore.addEventListener("click", (e) => { if (e.target.closest(".pinchip")) pinMore.open = false; });
    // the bar draws what fits of its four (§4.5a **the bar**, TD-3248): a chip wrapped off its one row is in +n ▾,
    // whose menu holds every pinned prompt, those drawn on the bar hidden
    // A bar too narrow for its text and one whole chip draws none (`nofit`): they are on the open composer. Read on
    // the bar's own resize, whose width its content never moves, and on each redraw that may show them
    const pinRow = $("#pinrow"), pinBar = $("#pinbar");
    let fitPins = () => {};
    if (pinRow && pinMore && pinBar) {
      fitPins = () => {
        pinBar.classList.remove("nofit");
        const chips = $$(".pinchip", pinRow);
        if (!pinBar.offsetParent || !chips.length) return;
        if (chips[0].offsetWidth > pinRow.clientWidth + 1) { pinBar.classList.add("nofit"); return; }
        const top = chips[0].offsetTop;
        const shown = new Set(chips.filter((c) => c.offsetTop === top).map((c) => c.dataset.i));
        let n = 0;
        $$(".menu .pinchip", pinMore).forEach((m) => { m.hidden = shown.has(m.dataset.i); if (!m.hidden) n++; });
        pinMore.hidden = !n; $("summary", pinMore).textContent = `+${n} ▾`;
      };
      new ResizeObserver(() => fitPins()).observe($("#composerbar"));
      fitPins();
    }
    // the pinned chips drawn again from the Saved tab's read (§4.5a *Focus composer* **pinned prompts**: *the Saved
    // tab's opening draws them again from its read*; TD-3249), on the open composer and on the bar, then wired and fit
    const drawPins = (rows) => {
      const pins = (rows || []).filter((r) => r.pinned && !r.error);
      const chipsEl = $("#promptchips");
      if (chipsEl) { chipsEl.innerHTML = pins.map((p) => AO.pinChipHtml(p, "btn sm chip")).join(""); chipsEl.classList.toggle("nopins", !pins.length); wirePins(chipsEl); }
      if (pinRow && pinMore && pinBar) {
        pinRow.innerHTML = pins.slice(0, 4).map((p, i) => AO.pinChipHtml(p, "btn sm chip", i)).join("");
        $(".menu", pinMore).innerHTML = pins.map((p, i) => AO.pinChipHtml(p, "", i, i < 4)).join("");
        pinMore.hidden = pins.length <= 4; $("summary", pinMore).textContent = `+${Math.max(0, pins.length - 4)} ▾`;
        pinBar.classList.toggle("nopins", !pins.length); wirePins(pinBar);
      }
      fitPins();
    };
    // design §4.5a *Focus composer* **Attach** / drop / paste (§4.4 *Attachment drop*, TD-002): each
    // file goes to the host agent through `/api/sessions/<id>/attach`, and the path it answers is
    // inserted at the composer's caret — Claude Code reads a path in a prompt — and nothing is sent
    // until Send. A drop on the terminal or the composer and an image pasted into the composer take
    // the same road; a paste that carries text is the text's, as before. Not while the composer is
    // closed: an unattended session takes nothing typed (§4.5 screen 2 *Focus watches*). A screenshot
    // pasted on the terminal takes it too, its path pasted there (`pasteClip` above, TD-479).
    attachFiles = AO.wireAttach({
      button: $("#attach"), input: $("#attachfile"), composer: $("#composer"), compose,
      targets: [$("#term"), compose, ...($("#composerbar") ? [$("#composerbar")] : [])],
      fail: banner, cancel: $("#attachcancel"),
      unfold: cbar ? (() => (phone.narrow() ? openSheetComposer() : cbar.open())) : null, mirror: cbar ? { button: $("#cbattach"), cancel: $("#cbcancel") } : null,
      upload: AO.attachUpload(id, Number($("#attach").dataset.piece)),
    });

    function banner(text) { const b = $("#fbanner"); b.textContent = text; b.classList.remove("hidden"); setTimeout(() => b.classList.add("hidden"), 7000); }
    // the **Prompts** card (§4.5 *The Prompts card*, TD-977; two tabs, TD-3249): **Sent** drawn from the delta while the
    // record holds a prompt, a press scrolling this window's terminal back to it, a miss offering the Transcript;
    // **Saved** drawn wherever the composer is, read from `/api/saved_prompts` at each opening of the tab — Saved
    // pressed, or the card unfolded with Saved chosen — never on a delta, the read drawing the pinned chips again too
    let promptsV = [], promptsGone = false, sentOn = false, savedOn = false, tabShown = null, savedRead = null, savedPicked = "";
    let savedSeen = false;  // the Saved list shown at the last look: a read is made as it comes into view
    const promptsMissed = new Set();
    const pcard = $("#promptscard"), TAB_KEY = "focus.tab.prompts";
    const savedWhy = () => (compose.disabled ? ($("#composehint").textContent || "nothing can be put in the composer now") : "");
    // the filter over a tab of more than eight rows: rows hidden, never dropped, so a redraw applies it again
    function applyFilter(field, list, texts) {
      if (!field || !list) return;
      const on = texts.length > AO.PROMPT_FILTER_PAST;
      if (!on && field.value) field.value = "";
      field.hidden = !on;
      const keep = AO.filterKeep(texts, on ? field.value : "");
      $$(".prow", list).forEach((r, i) => { r.hidden = !keep[i]; });
    }
    function drawSent() {
      $("#promptlist").innerHTML = AO.promptsHtml(promptsV, id, promptsMissed, promptsGone || paneGone);
      applyFilter($("#pfsent"), $("#promptlist"), AO.sentFilterTexts(promptsV));
    }
    function drawSaved() {
      const list = $("#savedlist"); if (!list) return;
      if (!savedRead) { list.innerHTML = `<span class="note">reading…</span>`; return; }
      list.innerHTML = AO.savedHtml(savedRead.rows, savedRead.more, savedPicked, savedWhy());
      $("#savedfoot").innerHTML = AO.savedFoot(savedRead);
      applyFilter($("#pfsaved"), list, AO.savedFilterTexts(savedRead.rows));
    }
    async function readSaved() {
      try {
        const r = await fetch("/api/saved_prompts");
        if (!r.ok) throw new Error(`${r.status}`);
        savedRead = await r.json();
      } catch (e) {
        savedRead = savedRead || { rows: [], more: 0, folder: "", file_form: false };
        banner(`Saved prompts could not be read: ${e.message}`);
      }
      $("#ptsavedn").textContent = String((savedRead.rows || []).length);
      drawSaved(); drawPins(savedRead.rows);
    }
    // which tab is shown, the heading's tabs (a lone tab drawn as the heading alone), and the read when Saved comes into view
    function drawTabs() {
      if (!pcard) return;
      tabShown = AO.promptTab(store.get(TAB_KEY, "sent"), sentOn, savedOn);
      pcard.classList.toggle("hidden", !tabShown);
      const lone = sentOn !== savedOn;
      for (const [t, on] of [["sent", sentOn], ["saved", savedOn]]) {
        const b = $(`#ptab${t}`);
        b.hidden = !on; b.classList.toggle("on", tabShown === t); b.classList.toggle("lone", lone);
        b.setAttribute("aria-selected", tabShown === t ? "true" : "false"); b.tabIndex = lone ? -1 : 0;
        $(`#pp${t}`).hidden = tabShown !== t;
      }
      $("#promptscount").textContent = sentOn ? AO.promptsSummary(promptsV) : "";  // the Sent tab's, empty with none
      const seen = !!(pcard.open && tabShown === "saved");
      if (seen && !savedSeen) readSaved();
      savedSeen = seen;
    }
    function renderPrompts(v) {
      if (!pcard) return;
      promptsV = Array.isArray(v.prompts) ? v.prompts : [];
      sentOn = !!promptsV.length;
      // the Saved tab goes with the composer (§4.5 *The Prompts card*): a Take over draws it with no reload
      savedOn = !v.unattended && !["exited", "closed", "scheduled"].includes(v.state);
      $("#ptsentn").textContent = String(promptsV.length);
      promptsGone = paneGone || AO.paneIsGone(v);
      drawSent();
      if (savedRead) drawSaved();  // the disabled box's reason on the rows' hover; no read
      drawTabs();
    }
    if (pcard) {
      pcard.addEventListener("toggle", drawTabs);
      $("#ptabs").addEventListener("click", (e) => {
        const b = e.target.closest("button.ptab"); if (!b || b.classList.contains("lone")) return;
        store.set(TAB_KEY, b.dataset.tab);
        if (!pcard.open) pcard.open = true;  // its toggle draws the tabs
        drawTabs();
      });
      // the filter: typing narrows, Enter presses the first row left that can be pressed, Esc empties it
      for (const [field, list, texts, draw] of [["#pfsent", "#promptlist", () => AO.sentFilterTexts(promptsV), drawSent],
        ["#pfsaved", "#savedlist", () => AO.savedFilterTexts(savedRead ? savedRead.rows : []), drawSaved]]) {
        const f = $(field);
        f.addEventListener("input", () => applyFilter(f, $(list), texts()));
        f.addEventListener("keydown", (e) => {
          if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); f.value = ""; draw(); }
          else if (e.key === "Enter") {
            e.preventDefault();
            const b = $$(".prow", $(list)).filter((r) => !r.hidden).map((r) => $("button.prbtn", r)).find((x) => x && !x.disabled && x.getAttribute("aria-disabled") !== "true");
            if (b) b.click();
          }
        });
      }
    }
    const plist = $("#promptlist");
    if (plist) plist.addEventListener("click", async (e) => {
      const b = e.target.closest("button.prbtn"); if (!b || b.disabled || jumper.busy()) return;
      const p = promptsV[+b.dataset.i]; if (!p) return;
      const ops = AO.jumpOpenings(promptsV, +b.dataset.i);
      const landed = ops ? await jumper.press(ops) : false;
      if (landed === null) return;
      if (landed) promptsMissed.delete(String(p.at || "")); else promptsMissed.add(String(p.at || ""));
      drawSent();
    });
    // a Saved row's press puts the body in the composer, unsent, its first placeholder selected (`AO.insertSaved`),
    // and marks it the last picked until the page reloads; nothing while the composer's box is disabled
    const slist = $("#savedlist");
    if (slist) slist.addEventListener("click", (e) => {
      const b = e.target.closest("button.prbtn"); if (!b || !savedRead) return;
      const r = savedRead.rows[+b.dataset.i]; if (!r || r.error) return;
      if (!AO.insertSaved(compose, r.body, unfoldComposer)) return;
      savedPicked = r.file;
      $$(".srow", slist).forEach((x) => x.classList.toggle("picked", x.dataset.i === b.dataset.i));
    });
    // **+ New** (§4.5 *The page edits no prompt*): the UI writes untitled.md, then its link is followed; where the press's
    // activation has lapsed by the answer the browser would not follow it, so a toast holds **Open**, the same link
    const sfoot = $("#savedfoot");
    if (sfoot) sfoot.addEventListener("click", async (e) => {
      const b = e.target.closest("#savednew"); if (!b || b.disabled) return;
      b.disabled = true;
      // timed as a press (§4.5 *Responsiveness*, TD-3191); a write the route answers with an error is refused
      await AO.timePress("saved_new", async (clock) => {
        let o;
        try { o = await (await clock.fetch("/api/saved_prompts/new", { method: "POST" })).json(); } catch (err) { o = { error: err.message }; }
        b.disabled = false;
        if (o.error) { clock.refused = true; AO.toast(`+ New failed: ${o.error}`, false); return; }
        const fl = o.file_link;
        if (fl && fl.url && AO.mayFollow()) AO.openEditor(fl.url, fl.label);
        else AO.madeToast(o.file, fl);
        readSaved();
      }).catch(() => { b.disabled = false; });
    });
    function render(v) {
      document.title = AO.focusTitle(v);
      iconLook(v);
      // the pinned prompts go with the composer, and on a session nothing can be sent to (§4.5a, TD-3248): a Take
      // over draws them; a pending permission or question disables them, set below with the box
      const pinOff = !!v.unattended || ["exited", "closed", "limited", "unreachable"].includes(v.state);
      for (const pc of [$("#promptchips"), $("#pinbar")]) if (pc) pc.classList.toggle("hidden", pinOff);
      if (!pinOff) fitPins();
      const readyNow = !!((v.ready || []).length && (v.ready || []).every(([, ok]) => ok));
      const cls = v.state_class, scraped = v.scraped ? " scraped" : "";
      // the pill's hover (§4.5a **state pill hover**, TD-490): the card's one text, from the view
      let head = `<span class="pill s-${cls}${scraped}" title="${esc(v.pill_title || "")}"><span class="dot"></span>${v.state_label}</span>`;
      const p = v.pending;
      // a subagent's prompt names its asker, and says the pane draws nothing until the deadline (§4.2,
      // §4.5a **Allow / Deny**, TD-950): `held_line.html`'s words, the deadline in the reader's clock
      const heldSpan = (h) => h ? ` <span class="meta held">from the ${esc(h.name)} subagent${h.deadline ? ` · the pane shows nothing until <span class="localtime" data-at="${esc(h.deadline)}" title="${esc(h.deadline)}">${esc(h.deadline)}</span>` : ""}</span>` : "";
      const held = heldSpan(v.state === "needs-you" ? v.held : null);
      // the open prompts beneath the newest, each answerable on its own line (§4.2 *Every entry is
      // answerable where it is drawn*, TD-950): `held_line.html`'s `prompt_line`, its buttons naming the call
      const others = v.state === "needs-you" ? (v.others || []).map((o) => `<div class="row gap wrap pline"><span class="meta">${esc(o.text)}</span>${o.answerable
        ? ` <span class="meta countdown" data-deadline="${esc(o.deadline)}"></span> <button class="btn sm" data-act="allow" data-id="${id}" data-call="${esc(o.call)}" data-line>Allow</button> <button class="btn sm" data-act="deny" data-id="${id}" data-call="${esc(o.call)}" data-line>Deny</button> <input class="denywhy" type="text" maxlength="200" data-id="${id}" placeholder="why? (optional)" aria-label="reason for Deny, optional: the session reads it">`
        : ""}${heldSpan(o.held)}</div>`).join("") : "";
      // Allow / Deny only for a tool with a permission channel (§4.3, §4.5a, TD-785): else the terminal's
      if (v.state === "needs-you" && p && p.kind === "permission" && v.permission_channel !== false) {
        head += ` <button class="btn sm primary" data-act="allow" data-id="${id}" data-call="${esc(p.tool_use_id || "")}">Allow</button> <button class="btn sm" data-act="deny" data-id="${id}" data-call="${esc(p.tool_use_id || "")}">Deny</button> <input class="denywhy" type="text" maxlength="200" data-id="${id}" placeholder="why? (optional)" aria-label="reason for Deny, optional: the session reads it"> <span class="meta">${esc(p.text)}</span> <span class="meta countdown" data-deadline="${p.deadline || ""}"></span>${held}${others}`;
        compose.disabled = true; $("#composehint").textContent = "a permission is pending: answer above";
      } else if (v.state === "needs-you" && p) {
        head += ` <span class="meta">${esc(p.kind)}: ${esc(p.text)}</span>${held}${others}`;
        compose.disabled = true; $("#composehint").textContent = "answer in the terminal above";
      } else if (v.state === "unreachable" && p && p.host_unreachable) {
        // design §4.4a: the hook still blocks on its node, and an answer from here cannot reach it
        head += ` <span class="meta">${esc(p.kind)}: ${esc(p.text)} — host unreachable: answer it at ${esc(v.host)}, in the tool's own dialog</span>`;
        compose.disabled = true; $("#composehint").textContent = "the host agent cannot be reached: nothing can be sent until it is back";
      } else if (AO.ended(v) || v.state === "unreachable") {
        // There is no turn to start or steer: the pane is dead or out of reach. The composer used
        // to sit enabled here and say nothing, which was merely useless; saying "starts a new
        // turn" at a dead session would be a lie, so the state that made the hint necessary is
        // the state that has to be excluded from it. The exited banner below offers the two real
        // next steps (Resume, New session here). TD-047.
        compose.disabled = true;
        // The banner below offers **Resume** only on a record that holds a tool session id — an
        // `exited` or a `closed` one, from TD-081 step 2 — so the hint must not promise it where
        // there is none (a `shell`, a command run).
        $("#composehint").textContent = v.state === "unreachable"
          ? "the host agent cannot be reached: nothing can be sent until it is back"
          : AO.ended(v) && v.adapter_id
            ? "this session's process has ended: resume it under its own name, or start a new one, below"
            : "this session's process has ended: start a new session here, below";
      } else {
        // design §4.3: one button, two jobs. A message to an `idle` session starts a turn; a
        // message to a `working` one steers the turn in flight. Both are the same paste and the
        // same Enter — only the person's intent differs, so it is said in the label and the hint
        // rather than in a second control (§4.5a still governs what controls exist). TD-047.
        compose.disabled = false;
        // `stalled?` is a `working` session that stopped producing output (§4.2) — a turn already
        // in flight, not an idle one — so it steers too, and the hint says the state is uncertain
        // rather than pretending otherwise. `limited` is its own case: §4.2 says nothing the
        // person does unblocks a cap, so it must not claim a turn starts now; the paste lands and
        // waits, and §4.5a's controls for it are Switch profile and Wait.
        compose.disabled = false;
        // a record with no agent (§4.5a *A record with no agent*, TD-666): no turn to steer — Send
        // always types the line and presses Enter, into the running command while one runs
        const agent = v.agent !== false;
        const steering = agent && (v.state === "working" || v.state === "stalled?");
        // a send that waits keeps *Sending…* and its *not confirmed* hint over a view event (TD-806)
        sender.label(steering ? "→ Steer" : "→ Send");
        $("#composehint").textContent = sender.hint(
          !agent ? (v.state === "working" || v.state === "stalled?" ? "types the line and presses Enter — into the command that is running" : "types the line and presses Enter")
          : v.state === "limited" ? "the profile is at its cap: what you send waits until the window resets"
          : v.state === "stalled?" ? "steers the turn in flight — this session looks stalled, so it may not be read until it moves"
          : steering ? "steers the turn in flight — this session is working, and Claude Code queues what you type"
          : "starts a new turn");
      }
      // a pending permission or question disables the pinned prompts (§4.5a **pinned prompts**, TD-3248); only the
      // ones this disabled are enabled again, so a chip's own hold on its send stands
      const pend = v.state === "needs-you" && !!p;
      $$(".pinchip").forEach((b) => {
        if (pend) { if (!b.disabled) { b.disabled = true; b.dataset.pendoff = "1"; } }
        else if (b.dataset.pendoff) { b.disabled = false; delete b.dataset.pendoff; }
      });
      const kept = AO.denyWhys($("#fstate"));
      $("#fstate").innerHTML = head;
      AO.restoreDenyWhys($("#fstate"), kept);
      // The mode toggle, named for what it does, and what it governs (design §4.5a, TD-096): the
      // composer is closed on an unattended session — it types, and typing is the disruption.
      // …**Take over** on the acts line as the next act, and **Hand back** in the same slot, a plain
      // bordered button; *Switch to unattended* alone in more ▾ (§4.5 *The Focus screen's anatomy*,
      // TD-964, TD-1408). Both read `mode_act`, and `mode_place` says which one is shown (none on an ended record). Until 2026-09-25 a card-era line below rewrote every mode
      // button's text to the bare mode word, so the header read *unattended* where the design
      // said *Take over* (seen on Paul's screenshot for TD-156).
      for (const el of [$("#fmodeact"), $("#fmodemenu")]) {
        if (!el || !v.mode_act) continue;
        el.textContent = v.mode_act; el.title = v.mode_title || "";
        el.dataset.unattended = v.unattended ? "1" : "0";
      }
      const ma = $("#fmodeact"); if (ma) ma.classList.toggle("hidden", v.mode_place !== "slot");
      // a taken-over member's Hand back is filled in the warning colour (§4.5 *A taken-over member is marked*, TD-1568)
      if (ma) ma.classList.toggle("tko", !!v.taken_over);
      // Take over on a member confirms (§4.5 *A taken-over member*, TD-1440): set or cleared from the view, so a
      // membership or mode change while Focus is open is followed; Hand back carries none
      for (const el of [ma, $("#fwatchgo")]) {
        if (!el) continue;
        if (v.mode_confirm) el.dataset.confirm = v.mode_confirm; else delete el.dataset.confirm;
      }
      // one outlined act (§4.5 *The card's anatomy*, row 6): Close session outranks Take over,
      // which is drawn plain beside it while the checklist passes; Hand back is never the outlined one
      if (ma) {
        ma.classList.toggle("next", !!v.unattended && !(readyNow && v.own));
        ma.classList.toggle("link", !!v.unattended && !!(readyNow && v.own));
      }
      renderPrompts(v);
      // the **Working** card (TD-156): the session's own words, and their age, from the delta
      const wc = $("#workingcard");
      if (wc) {
        const dg = v.doing;
        wc.classList.toggle("hidden", !dg);
        $("#workingtext").textContent = (dg && dg.text) || "";
        $("#workingage").textContent = dg && dg.age ? `says · ${dg.age} ago` : "";
      }
      const mm = $("#fmodemenu"); if (mm) mm.hidden = v.mode_place !== "menu";
      const fm = $("#fmode"); if (fm) fm.textContent = v.mode_line || (v.unattended ? "unattended" : "interactive");
      // no composer on an unattended session, nor on an ended one, which has nothing to send to (TD-964, TD-1405)
      const noComposer = !!v.unattended || AO.ended(v);
      const cp = $("#composer"); if (cp) cp.classList.toggle("hidden", noComposer);
      // the bar goes with the composer on an unattended session, and says why nothing can be sent (TD-500)
      const cb = $("#composerbar");
      if (cb) { const was = cb.classList.contains("hidden"); cb.classList.toggle("hidden", noComposer); if (was !== noComposer) fill(); }
      if (cbar) cbar.redraw();
      const tp = $("#tpaste");
      if (tp) tp.title = "paste the clipboard into the terminal (Ctrl+V, Ctrl+Shift+V, Shift+Insert, or right-click)" + (v.unattended ? " — not while you are watching: Take over first" : "");
      // §4.8a (TD-077 a2): the **suspended** mark rides the pushed delta like the state does. It
      // is drawn server-side at load and lives *outside* `#fstate` — a suspension is not a state —
      // so without this a person watching the very session that is suspended from somewhere else
      // would see the state change and not the mark, and the mark is the suspension's only record
      // (review of PR #306). Always in the page, hidden until it is true, as the banners are.
      // …and the two report-line marks that stand beside it, for the same reason (review of PR
      // #323): *out of work* and *restart wanted* are declared by the session while a person may
      // be watching it, and a chip drawn only at load would show neither the declaration nor the
      // claim that clears it. The words are the template's; this keeps them current.
      const oow = $("#foow");
      if (oow) {
        const o = v.out_of_work;
        oow.classList.toggle("hidden", !o);
        oow.title = (o && o.why) || "no reason recorded";
        oow.textContent = "out of work" + (o && o.age ? ` ${o.age}` : "");
      }
      const wait = $("#fwait");  // §4.5a **waiting** mark (TD-274): the view's words, its hover
      if (wait) {
        wait.classList.toggle("hidden", !v.waiting);
        wait.title = (v.waiting && v.waiting.full) || "";
        wait.textContent = (v.waiting && v.waiting.text) || "";
      }
      const rw = $("#frw");
      if (rw) {
        const r = v.restart_wanted, early = !!(r && r.early);
        rw.classList.toggle("hidden", !r);
        rw.classList.toggle("early", early);
        rw.title = ((r && r.why) || "no reason recorded")
          + (early ? ` — ${r.decided || "early"}, so a controller does not act on it: this one is for a person (design §4.9a)` : "");
        rw.textContent = "restart wanted" + (early ? (r.repeat ? ` · repeats ${r.repeat}` : " · early") : "")
          + (r && r.age ? ` ${r.age}` : "");
      }
      const bc = $("#fbc");
      if (bc) {
        bc.classList.toggle("hidden", !v.brief_changed);
        bc.title = (v.brief_changed && v.brief_changed.full) || "";
      }
      const rs = $("#frestarted");  // §4.5a **restarted** chip (TD-487): the view's words, its hover
      if (rs) {
        rs.classList.toggle("hidden", !v.restarted);
        rs.title = (v.restarted && v.restarted.hover) || "";
        rs.textContent = (v.restarted && v.restarted.text) || "";
        rs.dataset.until = (v.restarted && v.restarted.until) || "";
      }
      // …and the usage gate's pause (§4.5a **paused · usage**, TD-100): written and cleared by the
      // host agent's tick while a person may be watching, so it rides the delta too.
      const gt = $("#fgated");
      if (gt) {
        gt.classList.toggle("hidden", !v.gated);
        gt.title = (v.gated && v.gated.full) || "";
        gt.textContent = (v.gated && v.gated.text) || "paused · usage";
      }
      // …and a brief the composer did not take (§4.5a **brief not sent**, TD-339): the next prompt clears it
      const bu = $("#fbrief");
      if (bu) {
        bu.classList.toggle("hidden", !v.brief_unsent);
        bu.title = (v.brief_unsent && v.brief_unsent.full) || "";
        bu.textContent = (v.brief_unsent && v.brief_unsent.text) || "brief not sent";
      }
      const na = $("#fnoadapter");  // …and its tool's adapter missing on its host (§4.3, TD-3443)
      if (na) {
        na.classList.toggle("hidden", !v.adapter_missing);
        na.title = (v.adapter_missing && v.adapter_missing.full) || "";
        na.textContent = (v.adapter_missing && v.adapter_missing.text) || "";
      }
      const susp = $("#fsuspended");
      if (susp) {
        susp.classList.toggle("hidden", !v.suspended_note);
        susp.title = v.suspended_note || "";
      }
      // The ending banner (§4.5 *The Focus screen's anatomy* item 3, TD-964, built by TD-1405): its first line is the
      // ending in the card's words and its time and the buttons, and nothing else is written on it — the guess at the
      // cause only where the record does not name the ending (`ending_unnamed`) and the pane is gone; what was grey
      // text is in its **i** panel's paragraphs (`#help-exited`), and the transcript is the acts line's **Transcript**.
      const ex = $("#fexited");
      if (AO.ended(v)) {
        const q = `dir=${encodeURIComponent(v.dir || "")}&adapter=${encodeURIComponent(v.adapter || "claude-code")}`;
        const gone = AO.paneIsGone(v);
        const words = v.ending_text || v.state;
        const guess = v.ending_unnamed && gone ? ` <span class="meta endguess">— its pane is gone: killed, or the tmux server restarted</span>` : "";
        ex.innerHTML = `<b class="endwords">${esc(words)}</b>${guess} `
          // design §4.5a **Focus (exited / closed)** (TD-081 step 2): **Resume** is one press and no form — the same
          // name, so the record is replaced in place and keeps its mail — and **Resume with changes…** is that same
          // create as a filled-in form; a `closed` record resumes too. On a member it asks first, in the view's words
          // (`resume_confirm`, §4.5 *Resume on a member confirms too*, TD-1494), read again on every render
          + (v.adapter_id
            ? `<button class="btn sm primary" data-act="resume" data-id="${id}"${v.resume_confirm ? ` data-confirm="${esc(v.resume_confirm)}"` : ""}>Resume</button> `
              + `<button class="btn sm" data-act="resume-form" data-id="${id}">Resume with changes…</button> `
            : "")
          + `<a class="btn sm" href="/new?${q}" data-help-key="new-here">New session here</a> <button class="btn sm ghost" data-act="remove" data-verb="forgetting…" data-id="${id}">Forget</button>`
          // **Restart** where the card draws it (its `restartable`); the record has ended, so it asks nothing (TD-3440)
          + (v.restartable
            ? ` <button class="btn sm" data-act="restart" data-id="${id}">Restart</button>`
            : "");
        // §4.5a *The help text* (TD-167): each button's title its help sentence, by key from `helps.js` (§4.5 *Page
        // loads*: *Each fixed text once a page*, TD-3298), never composed here — Forget's with *forgotten by itself …*
        // on a line of its own on a closed record (§4.5a, TD-964)
        ["resume", "resume-form", "restart"].forEach((key) => $$(`[data-act="${key}"]`, ex).forEach((b) => { b.title = AO.help(key); }));
        $$('[data-help-key="new-here"]', ex).forEach((b) => { b.title = AO.help("new-here"); });
        $$('[data-act="remove"]', ex).forEach((b) => { b.title = AO.help("forget") + (v.closed_keep ? `\n${v.closed_keep}` : ""); });
        // the i panel's paragraph on how long the record stays, the view's own words (§4.4 *What the card says*, TD-3026)
        const kl = $("#fkeepline"); if (kl && v.keep_line) kl.textContent = v.keep_line;
        // a team's member: the i panel's Resume-vs-Restart paragraph (design §4.9a *One member back, today*)
        const mb = $("#fmemberback"); if (mb) mb.classList.toggle("hidden", !v.team);
        const mk = $("#exitedmark");
        if (mk) { ex.appendChild(mk.content.cloneNode(true)); AO.applyHelpMarks(ex); }
        ex.classList.remove("hidden");
      } else ex.classList.add("hidden");
      drawEnd(v);
      // the soft-key row (§4.5a, TD-990): gone with the ending, back on its other side while the page has a
      // terminal, and with the record's mode — Hand back hides it before its re-attach, Take over shows it
      if (softEl) softEl.classList.toggle("hidden", !AO.softShown(v, paneGone));
      // the phone's bars (TD-1299): the Watching line on an unattended record, the input bar on any live one, ⌨ where
      // the terminal takes keys; on an ended record neither bar
      const ended = AO.ended(v);
      const fw = $("#fwatch"); if (fw) fw.classList.toggle("hidden", !v.unattended || ended);
      const fb = $("#fibar"); if (fb) fb.classList.toggle("hidden", ended);
      const fk = $("#fkbd"); if (fk) fk.classList.toggle("hidden", !!v.unattended);
      lastV = v; drawAsk(v);
      const aid = $("#adapter_id"); if (aid) aid.textContent = v.adapter_id || "—";
      const tr = $("#ftranscript");
      if (tr) tr.classList.toggle("hidden", !v.adapter_id);
      // §4.5a Focus header **‹› VS Code** (TD-578): the transcript's link lands with the hook's file
      const te = $("#ftranscript_editor");
      // a file link (§4.6, TD-689): `href` and `data-label` alone — the transcript is one launch, so never `data-folder`
      if (te) { te.classList.toggle("hidden", !v.transcript_editor); if (v.transcript_editor) { te.href = v.transcript_editor.url; te.dataset.label = v.transcript_editor.label; } }
      $("#last_output").textContent = v.last_output ? fmtAge(v.last_output) + " ago" : "—";
      if (v.git && $("#gitline")) {  // a reaped record draws no Git card (§4.1, TD-979)
        // the one measure first (design §4.2, TD-080: *only on this machine*), then `ahead`, which
        // is *unmerged* and a different question — the template renders the same three parts
        const unpushed = v.git.unpushed ? ` · ${v.git.unpushed} unpushed${v.git.pushed_against ? ` vs ${v.git.pushed_against}` : ""}` : "";
        $("#gitline").textContent = (v.git_head || v.git.branch) + unpushed + (v.git.ahead ? ` · ${v.git.ahead} ahead` : "") + (v.git.behind ? ` · ${v.git.behind} behind` : "");
        // §4.5a *Git card: changed files* (TD-628): each path a link by the recent files' form, joined
        // to the worktree's top level the page was served (`s.git_root`), the same on load and each delta
        // …under the pick (TD-862): Working tree draws them; a commit or Session reads `git_files`
        if (gitPick) gitPick.update(v, s.editor, s.git_root);
        else $("#gitfiles").innerHTML = AO.gitFiles(v, s.editor, s.git_root);
      }
      const gp = $("#gitpick"); if (gp) gp.classList.toggle("hidden", !v.git);
      // §4.5a *Git card: working in* (TD-1988): redrawn from each view, a link where it serves `editor.cwd_url`
      const gc = $("#gitcwd"); if (gc) AO.paintWorkingIn(gc, v);
      // the person's `file_link` read again with each view (§4.5a *Settings page: You, file link*: *read by the
      // next file link, no reload*; TD-536) — in place, since the pane's link provider holds this object
      if (s.editor && v.editor) { s.editor.first = v.editor.first; s.editor.wait = v.editor.wait; }
      if (AO.focusCwd(s.editor, v) && pathLinks) pathLinks.clear();  // a move: each run asked again (TD-1988)
      AO.paintRecent(v, s.editor, $("#frecent"), $("#frecentdt"));
      // the Session card's summary (TD-964): the model once read, the tool until then; its hover the profile line
      const fmodel = $("#fmodel");
      if (fmodel && v.model_short != null) { fmodel.textContent = v.model_short; if (v.profile_line) fmodel.title = v.profile_line; }
      AO.paintLinks(v, $("#flinks"), $("#flinksdt"));
      // a record with no agent draws no Reports, Inbox or grants (§4.5a *A record with no agent*, TD-666):
      // nothing is derived for it and nothing reads its inbox — the template leaves the cards out
      if (v.agent !== false) { renderReports(v); renderInbox(v); renderSent(v); }
      renderGrants(v);
      renderStop(v);
      renderMembership(v);
      // the more ▾, Kill with it, is not drawn once the pane is gone (§4.5's exited state, TD-1997): a Kill's mark
      // ends at the redraw that hides it, on a shell's record as on an agent's
      const headMore = $("#fheadmore");
      if (headMore) {
        const gone = AO.paneIsGone(v);
        headMore.hidden = gone;
        if (gone) headMore.open = false;
      }
      if (v.agent === false) {
        // …and no checklist: Close session on any state Close is, its confirm the shell's (TD-666)
        const now = v.pane !== false && !["closed", "scheduled"].includes(v.state);
        const cm = $("#fclosemenu"); if (cm) cm.disabled = !now;
        $("#fclose").classList.toggle("hidden", !now);
        renderRail(v, false);
        return;
      }
      const checks = v.ready || [];
      // no Ready to close card on a `closed` record (TD-964): the template leaves it out, and one
      // that closes while the page is open loses it, there being nothing left to close
      const readyCard = $('details.side[data-side="ready"]');
      if (readyCard && v.state === "closed") readyCard.remove();
      const readySum = $("#readysum");
      if (readySum) {
        const sum = AO.readySummary(checks);
        readySum.textContent = sum.text; readySum.title = sum.title; readySum.classList.toggle("warnish", sum.warn);
      }
      const checkList = $("#checks");
      if (checkList) checkList.innerHTML = checks.map(([n, ok]) => `<div class="${ok ? "ok" : "bad"}">${ok ? "✓" : "✗"} ${esc(n)}</div>`).join("");
      // design §4.5a Focus header **Close session** (TD-156): the checklist passing on an idle or
      // exited session puts *ready to close ✓* on the identity line, in the card's words, and the
      // outlined Close session on the acts line; the side card's small Close is the same act.
      // the agent's own state is the checklist's first row (TD-679): one test, not a second one here
      const ready = !!(checks.length && checks.every(([, ok]) => ok));
      const closeBtn = $("#closebtn");
      // a member's checklist has no button: its Close is more ▾'s
      if (closeBtn) { closeBtn.disabled = !ready; closeBtn.classList.toggle("hidden", !v.own); }
      // more ▾'s Close also on the person's own session whose only failing row is a shell past SHELL_WAIT,
      // its confirm naming the shell (§4.5a *Close session*, TD-761: `shell_close`, the card's reading)
      const cm = $("#fclosemenu");
      if (cm) {
        cm.disabled = !(ready || v.shell_close);
        const ask = v.shell_close || v.close_confirm;  // cleared when empty: an agent's close asks nothing (TD-3440)
        if (ask) cm.dataset.confirm = ask; else delete cm.dataset.confirm;
      }
      // …and the next act only on the person's own session (`own`): a team member runs itself
      $("#fready").classList.toggle("hidden", !(ready && v.own));
      $("#fclose").classList.toggle("hidden", !(ready && v.own));
      renderRail(v, ready && v.state !== "closed");  // a closed record has no Ready to close card to open
    }
    // **» put away** / **«** (§4.5 *The panel put away*, §4.5a, TD-412): the panel to a 28px rail,
    // the terminal's box taking the width while the pane's grid stays (§4.6, TD-1919; Fit to window gives
    // the pane the width). Remembered per browser (`focus.side`), read by the template
    // before the first paint; the folds inside are untouched. The rail's glyphs are drawn from the
    // same delta the cards are, so it is as current as the panel: one per card with something to say.
    let railV = s, railReady = false, inboxN = 0;
    function renderRail(v, ready) {
      if (v) { railV = v; railReady = !!ready; }
      const txt = (el) => (el ? el.textContent : "");  // a record with no agent has neither card (TD-666)
      const lines = { reports: txt($("#reportscount")), inbox: txt($("#inboxcount")) };
      const html = AO.railHtml(railV, railReady, inboxN, lines, s.editor);
      const el = $("#railglyphs");
      if (el && el.innerHTML !== html) el.innerHTML = html;
    }
    AO.wireRail({
      side: $("#side"), away: $("#sideaway"), back: $("#sideback"), glyphs: $("#railglyphs"),
      card: (name) => $(`details.side[data-side="${name}"]`),
    });
    // design §4.5a **Reports** / **grants** chip (§4.8, TD-028 step 4). The lists come from the
    // pushed record, so a `progress` or `finding` call from anywhere shows up here without a reload.
    // the per-repo PR marks (§4.4 *Per-session views*, TD-617): the page's first load, kept by `repos`
    let prMarks = {}, reportsV = null;
    try { prMarks = JSON.parse(($("#reportscard") || {dataset: {}}).dataset.prMarks || "{}") || {}; } catch (e) { prMarks = {}; }
    function renderReports(v) {
      const progress = v.progress || [], findings = v.findings || [];
      const card = $("#reportscard");
      card.classList.toggle("hidden", !(progress.length || findings.length));
      $("#reportscount").textContent = [progress.length ? `${progress.length} progress` : "", findings.length ? `${findings.length} filed` : ""].filter(Boolean).join(" · ");
      const base = card.dataset.prBase || "", name = card.dataset.name || v.name || "this session";
      // the PR number as a link from a structured field — never from text a session wrote — and
      // **the PR's mark** after it, *merged* or *closed*, from the record's repo's map (`pr_repo`), which
      // the page's load and each `repos` push carry (§4.5a card **report line**, TD-193; §4.4, TD-617);
      // an open or unknown PR has none
      reportsV = v;
      const marks = prMarks[v.pr_repo || ""] || {};
      const prLink = (n) => (base ? `<a class="ref" href="${esc(base)}/pull/${encodeURIComponent(n)}" target="_blank" rel="noopener">#${esc(n)}</a>` : `#${esc(n)}`)
        + (marks[String(n)] ? ` <span class="st prmark">${esc(marks[String(n)])}</span>` : "");
      const row = (p) => {
        const derived = (p.source || "declared") !== "declared";
        // a reference is shown once (§4.5a **report line**, TD-095): an entry whose reference is
        // its PR never reads `#359 → #359` — the rule `report_line` follows for the card
        const st = p.review_pr
          ? `<span class="st claimed">claimed · in review ${prLink(p.review_pr)}</span>`
          : `<span class="st ${esc(p.status)}">${esc(p.status)}</span>`
            + (p.pr && String(p.ref) !== `#${p.pr}` ? ` <span class="st">→ ${prLink(p.pr)}</span>` : "");
        // the merged PRs of a claim still held (§4.8, TD-325): *claimed · slices #1025, #1027*,
        // each a link from the field, as `review_pr`'s is
        const sl = (p.status === "claimed" && p.slices) ? p.slices.filter((x) => x && x.pr) : [];
        const slices = sl.length ? ` <span class="st slices">· slices ${sl.map((x) => prLink(x.pr)).join(", ")}</span>` : "";
        const why = p.why ? ` <span class="st">${esc(p.why)}</span>` : "";
        return `<div class="rep${derived ? " derived" : ""}"><span class="ref" title="${derived ? "derived by the agent" : "declared by the session"}">${esc(p.ref)}</span>`
          + `${st}${slices}${why}<span class="grow"></span><span class="st age" data-since="${esc(p.at || "")}">${fmtAge(p.at)}</span></div>`;
      };
      const g = AO.reportGroups(progress);
      const heads = { progress: "in progress", review: "in review", done: "done", dropped: "dropped" };
      $("#progresslist").innerHTML = Object.keys(heads).filter((k) => g[k].length)
        .map((k) => `<div class="st repgroup">${heads[k]}</div>` + g[k].map(row).join("")).join("");
      // Drop, behind more ▾, on a declared in-progress claim only: a claim with a PR is in review,
      // and letting go of it is not what a person reading the panel means (TD-143)
      const drops = g.progress.filter((p) => p.status === "claimed" && (p.source || "declared") === "declared");
      // a declared entry carries no branch, and the session's checked-out one may be another
      // claim's (review of PR #586), so the confirm names none
      $("#reportsmenu").innerHTML = drops.map((p) => {
        const confirmText = `Let go of ${p.ref}'s claim? The lease ends and another session may take it; `
          + `its branch and any work on it stay; only ${name} can claim it again.`;
        return `<button data-act="drop" data-id="${id}" data-ref="${esc(p.ref)}" data-confirm="${esc(confirmText)}">Drop ${esc(p.ref)}…</button>`;
      }).join("");
      $("#reportsmore").hidden = !drops.length;
      $("#findinglist").innerHTML = findings.map((f) => {
        const derived = (f.source || "declared") !== "declared";
        const pri = f.priority ? ` <span class="st">${esc(f.priority)}</span>` : "";
        return `<div class="rep${derived ? " derived" : ""}"><span class="ref">${esc(f.ref)}</span><span class="st">filed</span>${pri}`
          + `<span class="grow"></span><span class="st age" data-since="${esc(f.at || "")}">${fmtAge(f.at)}</span></div>`;
      }).join("");
    }
    // design §4.5a Focus side panel **Inbox** (§4.10). Bodies never ride the pushed record ("A
    // bounded body"): the record carries `unread` and the `mail` marks, and when those change the
    // panel fetches the entries again through the `inbox` RPC — a person's read, which marks nothing.
    let inboxSig = null, inboxSoon = null, inboxFirst = true;
    function renderInbox(v) {
      const sig = JSON.stringify([v.unread || 0, v.mail || {}]);
      if (sig === inboxSig) return;
      inboxSig = sig; refreshInbox();
    }
    AO.refreshInbox = refreshInbox;
    function refreshInbox() {
      if (!$("#inboxcard")) return;  // a record with no agent: nothing reads its inbox (TD-666)
      clearTimeout(inboxSoon);
      inboxSoon = setTimeout(async () => {
        let got;
        try {
          const r = await fetch(`/api/sessions/${encodeURIComponent(id)}/inbox`);
          if (!r.ok) return;
          got = await r.json();
        } catch (e) { return; }
        const es = got.entries || [];
        $("#inboxcard").classList.toggle("hidden", !es.length);
        $("#inboxcount").innerHTML = AO.inboxSummary(got.unread || 0, es.length);
        inboxN = es.length; renderRail();
        $("#inboxlist").innerHTML = es.slice().reverse().map((e) => AO.mailEntry(e, id)).join("");
        AO.reopenFolds($("#inboxlist"));
        // the card's unread badge links here (`#inbox`): the card opens, folded at first as it is (TD-964)
        if (inboxFirst && location.hash === "#inbox" && es.length) { $("#inboxcard").open = true; $("#inboxcard").scrollIntoView({ block: "nearest" }); }
        inboxFirst = false;
      }, 150);
    }
    // design §4.5a Focus side panel **Sent** (§4.9b, TD-1409): the counts ride the record (`sent`,
    // `sent_open`) and draw the summary; the bodies are a person's read through `inbox` with `sent`,
    // fetched when the card is unfolded and again on each unfold — and while it is open, when the counts move.
    let sentSig = null;
    function renderSent(v) {
      const card = $("#sentcard");
      if (!card) return;  // a record with no agent sends no mail (TD-666)
      const n = v.sent || 0, waiting = v.sent_open || 0;
      card.classList.toggle("hidden", !n);
      const sum = $("#sentcount");
      sum.innerHTML = AO.sentSummary(n, waiting);
      sum.title = waiting ? `${waiting} ask${waiting === 1 ? "" : "s"} or steer${waiting === 1 ? "" : "s"} still waiting for an answer` : "";
      const sig = JSON.stringify([n, waiting, v.mail || {}, v.unread || 0]);
      if (sig !== sentSig) { sentSig = sig; if (card.open) refreshSent(); }
    }
    async function refreshSent() {
      let got;
      try {
        const r = await fetch(`/api/sessions/${encodeURIComponent(id)}/inbox?sent=1`);
        if (!r.ok) return;
        got = await r.json();
      } catch (e) { return; }
      const es = (got.entries || []).slice().reverse().sort((a, b) => String(b.at || "").localeCompare(String(a.at || "")));
      $("#sentlist").innerHTML = es.map(AO.sentEntry).join("") || `<div class="note">nothing kept</div>`;
      AO.reopenFolds($("#sentlist"));
    }
    if ($("#sentcard")) $("#sentcard").addEventListener("toggle", (ev) => { if (ev.target === ev.currentTarget && ev.target.open) refreshSent(); });
    // design §4.5a controllers chip + Members list (§4.8, TD-036). Both are membership, which is
    // read *across* records: a change on another session (a controller renamed, removed, or gone; a
    // member's state, lane or report) comes to this page as this session's own delta again, which
    // the server sends from the fleet it keeps (§4.4 *Per-session views*, TD-617) — so the page
    // reads no `/api/sessions`, and the chip never keeps saying who controlled it at page load.
    function renderMembership(v) {
      const el = $("#fcontrollers");
      if (el) {
        const cs = v.under || [];
        el.innerHTML = (cs.length
          ? "under " + cs.map((c) => `<button class="badge controller${c.gone ? " scraped" : ""}" data-act="uncontrol" data-id="${esc(id)}" data-who="${esc(c.id)}" title="${esc(c.id)} — click to remove it as a controller${c.gone ? " (its session is gone)" : ""}">${esc(c.name)} ×</button>`).join("")
          : `<span class="note">none — nobody may act on this session</span>`)
          + ` <button class="btn sm ghost" data-act="control-add" data-id="${esc(id)}" title="add a controller">+</button>`;
      }
      const box = $("#members"); if (!box) return;
      const ms = v.members || [];
      const mc = $("#memberscount"); if (mc) mc.textContent = String(ms.length);
      box.innerHTML = (ms.length
          ? ms.map((m) => `<div class="row gap"><a class="name" href="/focus/${encodeURIComponent(m.id)}">${esc(m.name)}</a>`
              + `<span class="meta">${esc(m.state || "")}</span>`
              + (m.lane ? `<span class="meta">${esc(m.lane)}</span>` : "") + `<span class="grow"></span>`
              + (m.report ? `<span class="meta">${esc(m.report)}</span>` : "") + `</div>`).join("")
          : `<div class="note">no members yet — <code>ao control ${esc(v.name || "")} add &lt;session&gt;</code>, or the controllers chip in a session's Session card</div>`)
        + `<div class="note">The sessions this one may act on. It needs both the grant and a place in each session's controllers (design §4.8).</div>`;
    }
    // design §4.5a Focus header **stops** badge (§6, TD-026): the one place a stop time can be
    // changed after the session started. The agent parses the time and refuses an interactive
    // session, so this only asks — the same division as the grants and controllers chips.
    // Two places, one control (TD-156): the Session card's row, always — *none — set* until one
    // is — and the identity line's note, drawn only while a stop time is set, as the reminder.
    function renderStop(v) {
      const el = $("#fstop"), row = $("#fstopset");
      if (el) {
        el.classList.toggle("hidden", !v.unattended || !v.stop_note);  // a flip to interactive takes the control away, not just the time
        el.textContent = v.stop_note || "no stop time";
        el.dataset.until = v.run_until || "";  // the record's own value: what the edit box is filled from
      }
      if (row) {
        row.hidden = !v.unattended;
        row.textContent = v.stop_note || "none — set";
        row.classList.toggle("off", !v.stop_note);
        row.dataset.until = v.run_until || "";
      }
    }
    function renderGrants(v) {
      const el = $("#fgrants"); if (!el) return;
      const all = (el.dataset.grants || "").split(",").filter(Boolean), held = v.capabilities || [];
      el.innerHTML = all.map((g) => {
        const on = held.includes(g);
        const title = on ? `revoke ${g} — it lets this session act on other sessions` : `grant ${g}: this session could send to, kill and close other sessions`;
        return `<button class="badge${on ? "" : " off"}" data-act="grants" data-id="${id}" data-grant="${esc(g)}" title="${esc(title)}"`
          + `${on ? "" : ` data-confirm="Grant ${esc(g)}? It lets this session send to, kill and close other sessions."`}>${esc(g)}</button>`;
      }).join("");
    }
    // The side panel's folds (design §4.5 *The Focus screen's anatomy*, TD-156): every card a
    // `<details>`, the template's `open` its default, this browser's choice remembered per card as
    // a team's fold is. A button in a card's summary (Ready to close's Close) must not also fold it.
    // TD-964 folded Reports, Inbox, Sent and Ready to close at first, so the choice is read under a
    // new key (`AO.sideFoldKey`); a card whose default did not change falls back to the old key's value.
    $$("details.side").forEach((d) => {
      const key = AO.sideFoldKey(d.dataset.side);
      d.open = store.get(key, AO.sideFoldKept(d.dataset.side) ? store.get(`focus.side.${d.dataset.side}`, d.open) : d.open);
      d.addEventListener("toggle", () => store.set(key, d.open));
    });
    document.addEventListener("click", (e) => { if (e.target.closest("details.side > summary button")) e.preventDefault(); });
    render(s); AO.remarkPresses(document); phone.render(s);
    const looked = AO.unseenLook(document, () => act(id, "seen", {}).catch(() => {}));
    looked(s);
    // the mode switch's answer (TD-2444): drawn as a delta would be, unless the page already drew a newer mode
    AO.modeAnswered = AO.modeAnswerer(id, {
      drawn: () => lastV,
      draw: (v) => { render(v); AO.remarkPresses(document); phone.render(v); },
      mode: () => mode,
      flip: (m) => { mode = m; reattach(); drawMark(); },
    });
    connectEvents((ev) => {
      // another record moved or went (the light stream): the strip's ▲ n and the switcher (TD-1299)
      if (ev.event === "session" && ev.id !== id && ev.state) phone.state(ev.id, ev.state);
      if (ev.event === "gone" && ev.id !== id) phone.gone(ev.id);
      if (ev.event === "session" && ev.id === id) {
        // a mode older than the one drawn — by the page's load, a delta or a press's answer — is not drawn (TD-2444)
        ev.session = AO.modeKept(ev.session, lastV);
        // The pushed delta is authoritative and arrives before any reconnect (TD-029): a closed or
        // pane-less session ends the terminal here, rather than letting it discover it by retrying.
        if (!paneGone && AO.paneIsGone(ev.session)) {
          endTerm("this session's pane is gone (see the banner).");
        }
        render(ev.session);
        AO.remarkPresses(document);  // a press out on this page marked again, ended where it draws the effect (TD-1997)
        phone.render(ev.session);  // after the re-mark, so the sheet's proxies read it
        if (ev.session.state && ev.session.state !== mk.state) {
          // silence is counted from when the session began working, not from a quiet idle before it
          if (ev.session.state === "working" && mk.lastByte != null) mk.lastByte = Date.now();
          mk.state = ev.session.state; drawMark();
        }
        if (!!ev.session.unattended !== mode) { mode = !!ev.session.unattended; reattach(); drawMark(); }
        // a visible Focus is the look, so a turn ending here is seen the moment it happens (TD-017, TD-1228)
        looked(ev.session);
      } else if (ev.event === "repos" && ev.root) {
        // a repo's PRs moved: its marks replace what the page held, and the Reports panel redraws (TD-617);
        // a light stream sends the marks alone, `null` for a repo dropped (TD-670)
        if (ev.pr_marks) prMarks[ev.root] = ev.pr_marks; else delete prMarks[ev.root];
        if (reportsV && reportsV.pr_repo === ev.root) { renderReports(reportsV); AO.remarkPresses($("#reportsmenu")); }
      }
      if (ev.event === "gone" && ev.id === id) {
        // A window never closes itself: closing what a person opened is the person's act (§4.5
        // *Pop out*). A popped one keeps saying why it is empty; a tab's banner fades as it did.
        if (!popped) { focusGone = true; banner("session removed"); }
        else AO.focusForgotten(s.name);
      }
    }, `light=1&focus=${encodeURIComponent(id)}`);
  };
  // ---- keys (design §4.5a **keys** and **?** overlay, §4.5 *Keys on every page*, TD-124) ----
  // One table of (keys, page, control), read by one `keydown` handler and by the `?` overlay, so
  // the two cannot drift. A key is a name for a control the page already draws: it presses that
  // control's element — the same click handler — and does nothing where the control is absent.
  // `sel` finds the control (inside the ringed card or row when `ring`), `text` narrows it to the
  // button whose label is one of those words; `move`, `g`, `focus` and `help` are the few keys
  // that press nothing: moving the ring, the team jump, the filter box, and this list.
  AO.KEYS = [
    { keys: ["1"], page: "all", control: "Sessions", sel: '.topbar .tab[href="/"]' },
    { keys: ["2"], page: "all", control: "Inbox", sel: "#personinbox" },
    { keys: ["3"], page: "all", control: "Queue", sel: "#queuetab" },
    { keys: ["n"], page: "all", control: "New session", sel: '.topbar a[href="/new"]' },
    { keys: ["/"], page: "all", control: "the filter box (Esc leaves it)", sel: "#filter, #ifilter", focus: true },
    { keys: ["?"], page: "all", control: "this list (? or Esc closes it)", help: true },
    // the side panel put away and brought back (§4.5 *The panel put away*, TD-412): whichever is drawn
    { keys: ["s"], page: "focus", control: "put the side panel away / bring it back", sel: ".side:not(.rail) #sideaway, .side.rail #sideback" },
    // the composer's bar (§4.5a *Focus composer* **the bar**, TD-500): opens it, where a bar is drawn
    { keys: ["c"], page: "focus", control: "open the composer", sel: "#composerbar:not(.hidden) #cbtext" },
    { keys: ["j", "ArrowDown"], page: "org", control: "ring the next card", move: 1 },
    { keys: ["k", "ArrowUp"], page: "org", control: "ring the previous card", move: -1 },
    { keys: ["g"], page: "org", control: "then a team's initial, or a group's number 1–9: jump to that team", g: true },
    // a team's + card (TD-379) is pressed by the same keys: its link is no session's, so it carries
    // no `data-focus` — `markPopped` would relabel it and the pop-out click would claim it
    { keys: ["Enter", "o"], page: "org", ring: true, control: "Focus (Details, or Focus window); on a team's + card, New session on that team", sel: "a[data-focus], a.plusgo" },
    { keys: ["Shift+Enter"], page: "org", ring: true, control: "Pop out", sel: '[data-act="popout"]' },
    { keys: ["a"], page: "org", ring: true, control: "Allow its permission", sel: '[data-act="allow"]:not([data-line])' },
    { keys: ["d"], page: "org", ring: true, control: "Deny its permission", sel: '[data-act="deny"]:not([data-line])' },
    // the fold (§4.5a *team card: fold*, TD-194): on a card it folds the card's team and the ring
    // goes to the header; on a folded team's header, as `Enter` there, it opens it
    { keys: ["f"], page: "org", ring: true, control: "fold its team (on a folded team's header, open it)", sel: "[data-fold]", fold: true },
    { keys: ["j", "ArrowDown"], page: "inbox", control: "ring the next row", move: 1 },
    { keys: ["k", "ArrowUp"], page: "inbox", control: "ring the previous row", move: -1 },
    // `Enter` is the ringed row's page where it has one — a mail row — else Open; `o` is Open always
    { keys: ["Enter"], page: "inbox", ring: true, control: "the row's page (else Open, Open board)", sel: "a.pagelink", alt: { sel: "a.btn", text: ["Open", "Open board"] } },
    { keys: ["o"], page: "inbox", ring: true, control: "Open (Open board)", sel: "a.btn", text: ["Open", "Open board"] },
    // the message page (§4.5 screen 6 *The message page*, TD-136): Back, the list's next and
    // previous entry as it was filtered, and the entry's own controls
    { keys: ["Escape"], page: "msg", control: "Back to the list, at this entry", sel: "#msgback" },
    { keys: ["j", "ArrowDown"], page: "msg", control: "the next entry of the list", step: 1 },
    { keys: ["k", "ArrowUp"], page: "msg", control: "the previous entry of the list", step: -1 },
    { keys: ["r"], page: "msg", ring: true, control: "Reply", sel: '[data-act="reply"]', text: ["Reply", "Overrule"] },
    { keys: ["s"], page: "msg", ring: true, control: "Snooze ▾ (opens the menu)", sel: "details.more > summary", text: ["Snooze"] },
    { keys: ["x"], page: "msg", ring: true, control: "Dismiss or Done", sel: "button", text: ["Dismiss", "Done"] },
    { keys: ["a"], page: "inbox", ring: true, control: "Allow", sel: '[data-act="allow"]' },
    { keys: ["d"], page: "inbox", ring: true, control: "Deny", sel: '[data-act="deny"]' },
    // a board row's Reply is `board_reply` (TD-280): `r` opens it as it opens a message's
    { keys: ["r"], page: "inbox", ring: true, control: "Reply", sel: '[data-act="reply"], [data-act="board_reply"]', text: ["Reply"] },
    { keys: ["s"], page: "inbox", ring: true, control: "Snooze ▾ (opens the menu)", sel: "details.more > summary", text: ["Snooze"] },
    { keys: ["x"], page: "inbox", ring: true, control: "Dismiss or Done", sel: "button", text: ["Dismiss", "Done"] },
    // **Go with it** on a `steer` row and on a board row with a default; and a row's answer buttons
    // — an `ask`'s suggested answers, a board item's answers — in the order written (TD-254, TD-255).
    // `1` and `2` are the page's on any row without them: `AO.keyAnswers` is where they yield.
    { keys: ["g"], page: "inbox", ring: true, control: "Go with it", sel: "button", text: ["Go with it", "Go with it: Works"] },
    { keys: ["1", "2", "3", "4"], page: "inbox", ring: true, control: "its answers, in the order written (a row without any: 1 Sessions, 2 Inbox, 3 Queue)", sel: ".btn.answer", nth: true },
  ];
  AO.keyPage = (path) => (path === "/" ? "org" : path === "/inbox" ? "inbox" : path.startsWith("/inbox/") ? "msg" : path.startsWith("/focus/") ? "focus" : "other");
  // the message page's one row is its entry: its keys press that row's controls, never a thread's
  // A folded team's header takes its cards' place in the Org's ring (TD-194): the cards are hidden,
  // so `shown` skips them, and the header is found in the page's order where they were.
  const RINGS = { org: "#groups .rline, #groups .sc, #groups .tgroup.folded:not(.filtering) > .ghead", inbox: ".inboxpage .mailrow", msg: ".msgentry" };
  // The event's name in the table, or null when the page must not take it: focus in anything
  // editable (a composer, the filter, a reply box, the *why?* box, the terminal's own textarea), or
  // a modifier other than Shift held — those keys are the browser's and the terminal's.
  AO.keyName = function (ev) {
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return null;
    const t = ev.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || "") || (t.closest && t.closest(".xterm")))) return null;
    return ev.key === "Enter" && ev.shiftKey ? "Shift+Enter" : ev.key;
  };
  // `answers`: the ringed row has answer buttons, so a digit is the row's (`nth`) and not the page's
  AO.keyEntry = (page, name, answers) => AO.KEYS.find((k) => (k.page === "all" || k.page === page) && k.keys.includes(name) && (!answers || k.nth || !/^[1-4]$/.test(name))) || null;
  // A row's own answer buttons, in the order written — never those of a row drawn inside it
  // **Not clear** (TD-1853) is no numbered answer: a sender's answers are, and a stray digit never sends an item back
  AO.keyAnswers = (row) => (row ? $$(".btn.answer:not(.notclear)", row).filter((el) => el.closest(RINGS.inbox) === row) : []);
  const shown = (el) => el.getClientRects().length > 0;
  const ringables = (page) => (RINGS[page] ? $$(RINGS[page]).filter(shown) : []);
  const ringed = (page) => (RINGS[page] && document.activeElement && document.activeElement.closest ? document.activeElement.closest(RINGS[page]) : null);
  // a team header that holds the ring after it was opened, where the ring stays (TD-194)
  const ringedHead = () => (document.activeElement && document.activeElement.closest ? document.activeElement.closest("#groups .tgroup > .ghead") : null);
  const ringTo = (el) => { if (!el) return; el.focus({ preventScroll: true }); el.scrollIntoView({ block: "nearest" }); };
  // A ringed card or row that is about to leave the page hands the ring to its neighbour.
  AO.handRing = function (el) {
    const page = AO.keyPage(location.pathname);
    if (!el || !RINGS[page] || !el.contains(document.activeElement)) return;
    const all = ringables(page), i = all.indexOf(el);
    const next = all[i + 1] || all[i - 1];
    if (next && next !== el) ringTo(next);
  };
  // The ringed thing's own control, or nothing: a key does nothing where the button is absent.
  // `label` is the button's words without its icon or ▾; `within` keeps a row's control its own,
  // never one of a row drawn inside it.
  AO.keyLabel = (t) => (t || "").replace(/[▾\s]+$/, "").replace(/^[^A-Za-z]+/, "");
  AO.keyControl = function (root, k, within) {
    return $$(k.sel, root).find((el) => !el.disabled
      && (!within || el.closest(within) === root)
      && (!k.text || k.text.includes(AO.keyLabel(el.textContent))));
  };
  function keyHelp() {
    const dlg = $("#keyhelp"); if (!dlg) return;
    if (dlg.open) { dlg.close(); return; }
    const page = AO.keyPage(location.pathname);
    const show = (k) => k.replace("ArrowDown", "↓").replace("ArrowUp", "↑");
    const rows = AO.KEYS.filter((k) => (k.page === "all" || k.page === page) && (!k.sel || k.ring || k.help || $(k.sel)));
    $("#keyrows").innerHTML = rows.map((k) => `<tr><td>${k.keys.map((x) => `<kbd>${esc(show(x))}</kbd>`).join(" ")}</td><td>${esc(k.control)}${k.ring ? ' <span class="dim">— on the ringed ' + (page === "org" ? "card" : "row") + "</span>" : ""}</td></tr>`).join("");
    $("#keynote").hidden = !RINGS[page];
    const back = document.activeElement;  // focus returns to where it was (§4.5a **?** overlay)
    dlg.addEventListener("close", () => { if (back && back.focus && document.contains(back)) back.focus({ preventScroll: true }); }, { once: true });
    dlg.showModal();
  }
  const helpBtn = $("#keyhelpbtn"); if (helpBtn) helpBtn.addEventListener("click", keyHelp);
  let gUntil = 0;
  function jumpTeam(key) {
    const secs = sections().filter((s) => !s.hidden);
    let dest = null;
    if (/^[1-9]$/.test(key)) dest = secs[+key - 1];
    else if (/^[a-z]$/i.test(key)) {
      const cur = ringed("org"), at = cur ? secs.indexOf(cur.closest(".tgroup")) : -1;
      const hit = (s) => (s.dataset.team || "").toLowerCase().startsWith(key.toLowerCase());
      dest = secs.slice(at + 1).find(hit) || secs.slice(0, at + 1).find(hit);
    }
    if (!dest) return;
    const card = $$(".sc", dest).find(shown);
    const head = dest.matches(".folded:not(.filtering)") ? $(".ghead", dest) : null;
    if (card) ringTo(card);
    else if (head) ringTo(head);  // a folded team: its header is the stop (TD-194)
    else { const b = $(".ghead button", dest); if (b) b.focus(); dest.scrollIntoView({ block: "nearest" }); }
  }
  document.addEventListener("keydown", (ev) => {
    const help = $("#keyhelp");
    if (help && help.open) { if (ev.key === "?") { ev.preventDefault(); help.close(); } return; }  // Esc: the dialog's own
    if (document.querySelector("dialog[open]")) return;  // the mail composer: nothing behind it takes a key
    const page = AO.keyPage(location.pathname);
    if (ev.key === "Escape" && ev.target && ev.target.matches && ev.target.matches("#filter, #ifilter")) { ev.target.blur(); return; }
    if (ev.aoMenuClosed) return;  // that `Esc` closed a pop-up menu, and does nothing else on the page (TD-1337)
    const name = AO.keyName(ev);
    if (name === null) return;
    if (gUntil) {
      const live = Date.now() < gUntil; gUntil = 0;
      if (live && page === "org" && name.length === 1) { ev.preventDefault(); jumpTeam(name); return; }
    }
    // Enter on a focused button or link is that button's own press, never the ringed card's
    if ((name === "Enter" || name === "Shift+Enter") && ev.target && ev.target.closest && ev.target.closest("button, a, summary")) return;
    // the digits yield to a ringed row that has answer buttons (§4.5a **keys**: the ring, TD-255)
    const answers = page === "inbox" && /^[1-4]$/.test(name) ? AO.keyAnswers(ringed(page)) : [];
    const k = AO.keyEntry(page, name, answers.length > 0);
    if (!k || (k.nth && !answers.length)) return;  // a digit on a row without answers is nobody's
    ev.preventDefault();
    if (k.nth) { const a = answers[Number(name) - 1]; if (a && !a.disabled) a.click(); return; }
    if (k.help) return keyHelp();
    if (k.g) { gUntil = Date.now() + 2000; return; }
    if (k.step) return AO.entryStep(k.step);
    if (k.move) {
      const all = ringables(page), cur = ringed(page), i = all.indexOf(cur);
      if (i < 0 && page === "org") {
        // the ring on a header just opened is no longer a stop: move from where it stands
        const at = document.activeElement && document.activeElement.closest && document.activeElement.closest("#groups .ghead");
        if (at) {
          const after = (el) => at.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING;
          return ringTo(k.move > 0 ? all.find(after) : all.filter((el) => !after(el)).pop());
        }
      }
      return ringTo(i < 0 ? all[0] : all[Math.min(Math.max(i + k.move, 0), all.length - 1)]);
    }
    let root = document;
    if (k.ring) { root = page === "msg" ? $(".msgentry") : ringed(page) || (k.fold && ringedHead()); if (!root) return; }
    // a team's fold by key (TD-194): `f` on a card folds its team and rings the header; `f` or
    // `Enter` on a ringed header opens or folds it, the ring staying on the header
    if (page === "org" && (k.fold || name === "Enter") && root.matches && root.matches(".ghead")) {
      toggleFold(root.parentElement); root.focus({ preventScroll: true }); return;
    }
    if (k.fold) {
      const sec = root.closest(".tgroup"), head = sec && $(".ghead", sec);
      if (!head || !$(".fold", head)) return;
      toggleFold(sec); ringTo(head); return;
    }
    let el = k.ring ? AO.keyControl(root, k, RINGS[page]) || (k.alt && AO.keyControl(root, k.alt, RINGS[page])) : $(k.sel);
    // a compact card's permission is answered in its team's facet (§4.5a *card: compact*, TD-176):
    // `a` / `d` on the ringed card press that facet's Allow / Deny for it
    if (!el && k.ring && page === "org" && root && root.classList.contains("compact") && /data-act="(allow|deny)"/.test(k.sel)) {
      const sec = root.closest(".tgroup");
      el = sec && $$(`.tsum ${k.sel}`, sec).find((b) => b.dataset.id === root.dataset.id && !b.disabled);
    }
    if (!el) return;
    if (k.focus) { el.focus(); return; }
    el.click();
    // Snooze ▾ opens its menu; the choice is a second press, so the focus goes to its first entry
    const menu = el.tagName === "SUMMARY" && el.parentElement;
    if (menu && menu.open) { const first = $(".menu button", menu); if (first) first.focus(); }
  });

  // The top bar is on every page and its chips are rendered server-side, so the fit is set up here
  // rather than in any one page's init (the script tag is at the end of the body: the DOM is up).
  window.addEventListener?.("resize", AO.fitBar);  // `?.`: the node probe of test_ui_inbox has no real window
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitUsage);  // the strip is measured in its own face
  fitUsage();
  AO.holdBar();
  AO.railFade($(".setrail"));
  AO.railFade($(".setchips"));
  // design §4.5a the ***i*** mark (TD-157, built by TD-167): the team card's, the Focus header's and
  // the exited banner's. One delegated press for all of them — a header or a banner is redrawn by
  // the stream, which would drop a listener bound to the button — and which are open is this
  // browser's memory, as the Inbox's marks are; a redraw puts it back (`applyHelpMarks`).
  const HELP_OPEN = (id) => "helpmark:" + id;
  AO.applyHelpMarks = function (root) {
    $$(".helpmark", root || document).forEach((b) => {
      const p = document.getElementById(b.dataset.info); if (!p) return;
      const on = !!store.get(HELP_OPEN(b.dataset.info), false);
      p.hidden = !on; b.setAttribute("aria-expanded", on ? "true" : "false");
    });
  };
  document.addEventListener?.("click", (e) => {
    const b = e.target.closest && e.target.closest(".helpmark"); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    const p = document.getElementById(b.dataset.info); if (!p) return;
    const on = p.hidden;
    p.hidden = !on; b.setAttribute("aria-expanded", on ? "true" : "false");
    store.set(HELP_OPEN(b.dataset.info), on);
  });
  AO.applyHelpMarks();
  // ---- the Settings page (design §4.5 screen 8, §4.5a *Settings page*; TD-148) ----
  // A reserve's line before the press lands, by the gate's own arithmetic (§6 *Usage gate*,
  // `sessionorc.settings.line`): `100 − n`, or `100 − n × days left` for `n/day`, days left counted
  // up to the window's reset. Pure, so the tests hold it to the server's cases.
  AO.reserveLine = function (text, resets, now) {
    const t = String(text || "").trim();
    if (!t) return { line: null, says: "no line" };
    const m = /^(\d+)\s*(\/day)?$/.exec(t);
    if (!m) return { error: "a reserve is a whole percent (30) or a percent per day (10/day)" };
    const n = Number(m[1]);
    if (n > 100) return { error: "a reserve is a whole percent from 0 to 100" };
    if (!m[2]) return { line: Math.max(0, 100 - n), says: `→ line ${Math.max(0, 100 - n)}%` };
    const at = resets ? Date.parse(resets) : NaN;
    if (!Number.isFinite(at)) return { line: null, says: "no line — the window reports no reset" };
    const left = Math.max(1, Math.ceil((at - (now || Date.now())) / 86400000));
    const line = Math.max(0, Math.min(100, 100 - n * left));
    return { line, says: `→ line ${line}% · ${left} day${left === 1 ? "" : "s"} left` };
  };
  // A metered card's field (§4.5a *Settings page: Usage*): an amount, `$5` or `20M tok`, or empty to
  // clear it; a percent is refused by naming the billing, as `set_settings` refuses it. The spend
  // beside the field stays until the press lands.
  AO.amountSays = function (text) {
    const t = String(text || "").trim();
    if (!t) return { says: "no amount" };
    if (/^\$\s*[\d,]*\.?\d+$/.test(t) || /^\d*\.?\d+\s*[Mm]?\s*tok$/.test(t)) return { says: `→ amount ${t}` };
    return { error: "a metered profile's reserve is an amount ($5, 20M tok), not a percent" };
  };
  // **schedule**'s window pick for a profile (§4.5a *Settings page: Teams*, TD-1346): the labels the page holds
  // for it, keeping `keep` where it is one of them, else the first; a profile with none takes a text field
  AO.scheduleWindowPick = function (held, profile, keep) {
    const labels = Array.isArray((held || {})[profile]) ? held[profile] : [];
    if (labels.length) return { labels, value: labels.includes(keep) ? keep : labels[0] };
    return { labels: null, value: keep || "", note: `no reading of ${profile} yet — the label is not checked` };
  };
  // **schedule**'s part of the team card's Save body: the rule whole, null off — and nothing where it did not
  // move from the drawn one (`was`, the row's JSON), so an unmoved Save writes nothing
  AO.scheduleBody = function (was, on, profile, window, who = "profile") {  // a switched team's rule names a login
    const rule = on ? { start: "reset", [who]: profile, window: String(window || "").trim() } : null;
    return JSON.stringify(rule) === was ? {} : { schedule: rule };
  };
  // **board items shown** (§4.5a, TD-220 slice 4): the pick and its number as `person.inbox.board_show`
  // — `next:<n>`, `due`, `<n>d`, `all`; a number left empty is the one drawn until typed (10, 7), and
  // one out of range goes to `set_settings`, whose refusal is said in place
  AO.boardShow = function (mode, next, days) {
    const n = (v, dflt) => (String(v || "").trim() === "" ? dflt : String(v).trim());
    if (mode === "next") return `next:${n(next, 10)}`;
    if (mode === "days") return `${n(days, 7)}d`;
    return mode === "due" || mode === "all" ? mode : "next:10";
  };
  // §4.5 screen 16 *The section index* (TD-2903): the rail's links under Settings and, where the rail is a row, the chips; the section in
  // view marked as the current page is, with `aria-current="true"` — the last whose head has passed under the held bar
  AO.sectionIndex = function () {
    const links = $$(".railsecs a[data-sec], .setchips a[data-sec]");
    const secs = [...new Set(links.map((a) => a.dataset.sec))].map((id) => document.getElementById(id)).filter(Boolean);
    if (!secs.length || typeof getComputedStyle !== "function") return;  // no layout to read (a test's stub page)
    let shown = "";
    const mark = () => {
      const bar = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--barh")) || 0;
      let cur = secs[0];
      // a section is in view once its head is in the top quarter under the bar
      const line = bar + Math.max(48, (window.innerHeight - bar) / 4);
      for (const sec of secs) if (sec.getBoundingClientRect().top <= line) cur = sec;
      // at the page's foot the last sections cannot reach the top: the last one is in view
      if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) cur = secs.at(-1);
      const chips = $(".setchips");
      const at = `${cur.id} ${chips ? chips.clientWidth : 0}`;  // a desk draws no chips (0): scrolled again when their width changes
      if (at === shown) return;
      shown = at;
      links.forEach((a) => {
        const on = a.dataset.sec === cur.id;
        a.classList.toggle("on", on);
        if (on) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
      });
      const chip = $(`.setchips a[data-sec="${cur.id}"]`);
      const row = chip && chip.parentElement;
      if (row && row.scrollWidth > row.clientWidth) row.scrollLeft = Math.max(0, chip.offsetLeft - row.clientWidth / 2 + chip.offsetWidth / 2);
    };
    // once a page: a page drawn again in place (`AO.drawAgain`) marks its own sections, not the ones it replaced
    if (AO.sectionMark) { window.removeEventListener("scroll", AO.sectionMark); window.removeEventListener?.("resize", AO.sectionMark); }
    AO.sectionMark = mark;
    window.addEventListener("scroll", mark, { passive: true });
    window.addEventListener?.("resize", mark);
    mark();
  };
  AO.settings = function () {
    const page = $("#setpage"); if (!page) return;
    AO.sectionIndex();
    // the team page's **Start** / **Wind down** (§4.5a *Team page: the head*, TD-2059): the card's own presses. This
    // page has no event stream, so a press re-reads the head a few times while the team's sessions start or wind down
    const teamHead = $("#teamhead", page);
    if (teamHead) {
      wireGroups(teamHead);
      let reads = 0;
      const reread = async () => {
        const mine = ++reads;
        try {
          const r = await fetch(location.pathname);
          if (!r.ok || mine !== reads) return;
          const got = new DOMParser().parseFromString(await r.text(), "text/html").querySelector("#teamhead");
          // compared as drawn (`AO.sameDrawn`): a Start or Wind down hovered once carries the `title` helps.js set
          if (got && mine === reads && !AO.sameDrawn(teamHead, got)) teamHead.innerHTML = got.innerHTML;
        } catch (e) {}  // the next read, or a reload, says it
      };
      AO.teamHeadMoved = () => [0, 3000, 10000, 30000].forEach((ms) => setTimeout(reread, ms));
    }
    // each Settings write timed as `settings_<section>` (§4.5 *Responsiveness*, TD-3191)
    const post = (section, body) => AO.timePress(`settings_${section}`, async (clock) => {
      const r = await clock.fetch(`/api/settings/${section}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
      return r.json();
    });
    // the refusal, or the *applies on the next tick*, in place on the card (§4.5a: refusals are the RPC's words in place)
    // said on the card as the page stands: one another save's swap drew again is said in the region drawn
    const say = (form, text, bad) => {
      const el = $(".setsaid", AO.liveOf(form) || form); if (!el) return AO.toast(text, !bad);
      el.textContent = text; el.classList.toggle("warn", !!bad);
    };
    // a team row the home refused, and not edited since, keeps its words on its card however often the card is drawn
    // again (another row's save drawn in place among them: §4.5 *Responsiveness*, rule 3)
    const refusedSay = (f) => { const m = f && AO.teamSaid.get(f.dataset.team); if (m) say(f, m, true); return !!m; };
    $$("form[data-autosave]", page).forEach(refusedSay);
    // **Brief me** (§4.5a Director card, §4.9b *Brief me*, TD-1938): starts the person's own session and opens its Focus
    $$(".setdirbrief", page).forEach((btn) => btn.addEventListener("click", () => AO.timePress("director_brief", async (clock) => {
      btn.disabled = true;
      try {
        const r = await clock.fetch("/api/director/brief", { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
        if (!r.ok) { let t = r.statusText; try { t = (await r.json()).detail || t; } catch (e) {} throw new Error(t); }
        const to = (await r.json()).focus;
        clock.moving = true; location.href = to;
      } catch (err) { say(btn.closest("form"), err.message, true); btn.disabled = false; clock.refused = true; }
    })));
    $$(".setcard[data-section='usage'] .setin", page).forEach((inp) => {
      const out = inp.parentElement.querySelector(".setline");
      inp.addEventListener("input", () => {
        const got = inp.dataset.metered ? AO.amountSays(inp.value) : AO.reserveLine(inp.value, inp.dataset.resets);
        out.textContent = got.error || (inp.value.trim() === (inp.defaultValue || "").trim() ? out.dataset.was : got.says);
        out.classList.toggle("warn", !!got.error);
      });
    });
    // the days choice reads *due this week* at 7 and *due within n days* otherwise; typing a number picks its choice
    $$(".setboard input[type=number]", page).forEach((inp) => inp.addEventListener("input", () => {
      const row = inp.closest(".setboard"), pick = inp.closest("label").querySelector("input[type=radio]");
      if (pick) pick.checked = true;
      if (inp.name === "board_days") { const d = inp.value.trim() || "7"; $(".setdayswords", row).textContent = d === "7" ? "due this week" : `due within ${d} days`; }
    }));
    // **balance** (§4.5a): turned on with nothing drawn, the fields start at 10, 2d and ticked; off, they are not the person's to type in
    $$(".setbalance", page).forEach((row) => {
      const f = row.closest("form"), on = f.elements.balance_on, parts = [f.elements.balance_prs, f.elements.balance_oldest, f.elements.balance_review];
      on.addEventListener("change", () => {
        parts.forEach((p) => { p.disabled = !on.checked; });
        if (on.checked && !parts[0].value.trim() && !parts[1].value.trim() && !parts[2].checked) { parts[0].value = "10"; parts[1].value = "2d"; parts[2].checked = !parts[2].hidden; }  // a switched team has no reader's-queue line (§4.9d)
      });
    });
    // **schedule** (§4.5a, §6 *Schedule*, TD-1346): off, the picks are not the person's to move but keep their
    // values; a profile pick redraws the window pick from the labels the page holds, keeping the label where the
    // new profile reports it, else its first — a text field where it has none. Cancel's `reset` puts the drawn
    // control back, which `form.reset()` alone cannot rebuild, so the dirty test sees the same elements.
    AO.scheduleWindow = (row, profile, keep) => {
      let held = {}; try { held = JSON.parse(row.dataset.labels || "{}"); } catch (e) {}
      const pick = AO.scheduleWindowPick(held, profile, keep);
      const slot = $(".setschedwin", row), off = !row.closest("form").elements.schedule_on.checked;
      if (pick.labels) {
        const sel = document.createElement("select"); sel.className = "input setin"; sel.name = "schedule_window";
        pick.labels.forEach((l) => sel.append(new Option(l, l)));
        sel.value = pick.value; sel.disabled = off;
        slot.replaceChildren(sel);
      } else {
        const inp = document.createElement("input"); inp.className = "input setnum"; inp.name = "schedule_window";
        inp.placeholder = "week"; inp.autocomplete = "off"; inp.spellcheck = false; inp.value = pick.value; inp.disabled = off;
        const note = document.createElement("span"); note.className = "note"; note.textContent = pick.note;
        slot.replaceChildren(inp, " ", note);
      }
    };
    $$(".setschedule", page).forEach((row) => {
      const f = row.closest("form"), on = f.elements.schedule_on, slot = $(".setschedwin", row);
      slot.dataset.drawn = slot.innerHTML;
      on.addEventListener("change", () => { f.elements.schedule_profile.disabled = !on.checked; f.elements.schedule_window.disabled = !on.checked; });
      f.elements.schedule_profile.addEventListener("change", () => AO.scheduleWindow(row, f.elements.schedule_profile.value, f.elements.schedule_window.value.trim()));
      f.addEventListener("reset", () => { slot.innerHTML = slot.dataset.drawn; f.elements.schedule_profile.disabled = !on.defaultChecked; });
    });
    // the form's balance as `set_settings` takes it, keys in the file's order: null off, a whole number where prs is one
    AO.balanceOf = (f) => {
      if (!f.elements.balance_on.checked) return null;
      const bal = {}, prs = f.elements.balance_prs.value.trim(), oldest = f.elements.balance_oldest.value.trim();
      if (prs) bal.prs = /^[0-9]+$/.test(prs) ? Number(prs) : prs;
      if (oldest) bal.oldest = oldest;
      if (f.elements.balance_review.checked && !f.elements.balance_review.hidden) bal.review = true;
      return bal;
    };
    const forms = {
      // a reserve on a window the account no longer reports (a `.setstale` row, TD-1680) is sent as a clear
      usage: (f) => ["usage", { account: f.dataset.account, reserves: Object.fromEntries([...$$(".setstale", f).map((r) => [r.dataset.label, ""]), ...$$(".setin", f).map((i) => [i.name, i.value.trim()])]) }],
      max_age: (f) => ["max_age", { max_age: f.elements.max_age.value.trim() }],  // **trust a reading for** (TD-233)
      settle: (f) => ["settle", { settle: f.elements.settle.value.trim() }],  // **settle** (§4.5a, TD-710)
      keep: (f) => ["keep", { unattended_keep: f.elements.unattended_keep.value.trim() }],  // **keep ended sessions** (TD-3026)
      teams: (f) => {
        // the running settings are on the team page (§4.9d, TD-2059): the Settings card sends its flow pick alone
        const body = { team: f.dataset.team };
        const rs = f.elements.reserve;  // written only when it moved, so a save never reverts another tab's
        if (rs && rs.value.trim() !== rs.dataset.was) body.reserve = rs.value.trim();
        if (f.elements.until && f.elements.until.value.trim() && f.elements.stops.value === "at") body.until = f.elements.until.value.trim();
        if (f.elements.stops && f.elements.stops.value === "never" && f.elements.stops.dataset.was === "at") body.until = null;
        // **when work appears** (§6 rule 8): written only when the pick moved, so *ask me (default)* leaves the key absent
        const ow = f.elements.on_work; if (ow && ow.value !== ow.dataset.was) body.on_work = ow.value;
        // **balance** (§6 *Balance*): the lines whole, written only when they moved; off is null, an empty field no line
        const row = $(".setbalance", f);
        if (row) { const bal = AO.balanceOf(f); if (JSON.stringify(bal) !== row.dataset.was) body.balance = bal; }
        // **schedule** (§6 *Schedule*, TD-1346): the rule whole, written only when it moved; off is null
        const sr = $(".setschedule", f);
        if (sr) Object.assign(body, AO.scheduleBody(sr.dataset.was, f.elements.schedule_on.checked, f.elements.schedule_profile.value, f.elements.schedule_window.value, sr.dataset.who));
        // **flow** (§4.9c): written only when the pick moved, and nothing more (TD-356)
        const fl = f.elements.flow; if (fl && fl.value !== fl.dataset.was) body.flow = fl.value;
        return ["teams", body];
      },
      you: (f) => {
        const mode = f.elements.open_in.value;
        const open_in = mode === "template" ? { label: f.elements.label.value.trim(), url: f.elements.url.value.trim() } : mode;
        // a template's **file** (TD-536): sent only when written, so an empty field leaves the url's road
        if (mode === "template" && f.elements.file && f.elements.file.value.trim()) open_in.file = f.elements.file.value.trim();
        // **file link** (§4.5a, §5 `person.file_link`, TD-536): the switch and the wait, read by the next file link
        const file_link = f.elements.folder_first ? { folder_first: f.elements.folder_first.checked, wait: f.elements.wait.value === "" ? null : Number(f.elements.wait.value) } : undefined;
        const terminal = { size: f.elements.size.value ? Number(f.elements.size.value) : null, face: f.elements.face.value.trim() || null, copy_on_select: f.elements.copy_on_select.checked };
        // **attachment bound** (TD-478): an empty field clears `person.attach.max`, back to its default
        const attach = { max: f.elements.attach_max ? f.elements.attach_max.value.trim() || null : null };
        // **composer** (§4.5a *Focus composer* **the bar**, TD-500): folded or open, read on the next Focus load
        const composer = f.elements.composer ? f.elements.composer.value : undefined;
        // **undo an answer for** (§4.5a, TD-3496): an empty field clears it, back to 5
        const answer_undo = f.elements.answer_undo ? (f.elements.answer_undo.value === "" ? null : Number(f.elements.answer_undo.value)) : undefined;
        return ["you", { open_in, file_link, terminal, attach, composer, answer_undo, inbox: { board_show: AO.boardShow(f.elements.board_show.value, f.elements.board_next.value, f.elements.board_days.value) } }];
      },
      // **Telegram** (§4.5a **You**, §4.10; TD-319): the three fields whole, an empty one cleared by the route
      // **weights** (§4.5a *Settings page: Usage*, TD-832): the rows whole; the route sends what differs from the default
      spend: (f) => ["spend", { as_of: f.elements.as_of.value.trim(), rows: $$(".setwrows .setweight", f).map((r) => Object.fromEntries($$("input", r).map((i) => [i.name, i.value.trim()]))) }],
      notify: (f) => ["notify", { telegram: { on: f.elements.tg_on.checked, secrets: f.elements.tg_secrets.value.trim(), link: f.elements.tg_link.value.trim() } }],
      // **Push** (§4.5a **You**, §4.10; TD-1305): the three `notify.push` fields whole, an empty secrets cleared
      push: (f) => ["push", { on: f.elements.push_on.checked, telegram: f.elements.push_tg.value, secrets: f.elements.push_secrets.value.trim() }],
      // **Sweep** (§4.5a, §4.9b *The switch*, TD-1091): the three fields whole, an empty one cleared by the route
      // a switched host draws no **profile** (§4.9e drops `sweep.profile`, §4.5 screen 16 *What moves*)
      sweep: (f) => ["sweep", { on: f.elements.sweep_on.checked, every: f.elements.sweep_every.value.trim(), profile: f.elements.sweep_profile ? f.elements.sweep_profile.value : "" }],
      // **Director** (§4.5a, §4.9b *A level the person sets*, TD-662): the org's level, groom every, and each repo's pick
      // **suites at once** (§4.5a **Hosts**, §6 *Suites at once*, TD-2591): the one field, empty for the host's own
      suites: (f) => ["suites", { host: f.dataset.host, suites: f.elements.suites.value.trim() }],
      director: (f) => ["director", { level: f.elements.director_level.value, groom: f.elements.director_groom.value.trim(), work: f.elements.director_work.checked ? "on" : "off", watch: f.elements.director_watch.value.trim(), delegate: [...(f.elements.director_merge && f.elements.director_merge.checked ? ["merge"] : []), ...(f.elements.director_direct && f.elements.director_direct.checked ? ["direct"] : []), ...(f.elements.director_decide && f.elements.director_decide.checked ? ["decide"] : [])], merge_paths: f.elements.director_merge_paths ? f.elements.director_merge_paths.value.trim() : "", review: f.elements.director_review ? f.elements.director_review.value : "none", digest_at: f.elements.director_digest_at ? f.elements.director_digest_at.value.trim() : "", repos: Object.fromEntries($$(".setdirrepo", f).map((r) => [r.dataset.repo, $(".setdirlevel", r).value])) }],
    };
    // **Save** and **Cancel** (§4.5a *Settings page*, TD-286): Save is pressable, and Cancel shown, only
    // while a field differs from what was drawn; Cancel puts the drawn values back, and a Save makes
    // what was saved the drawn values. A form's `reset()` is exactly *what was drawn*: the defaults.
    const state = (f) => JSON.stringify([...f.elements].filter((el) => el.name).map((el) => (el.type === "checkbox" || el.type === "radio" ? el.checked : el.value)));
    const settle = (f) => {
      // **open in**'s template fields and **file link**'s wait, disabled with the switch off (§4.5a *Settings page:
      // You*, TD-536): drawn from the fields as they stand, so a value a page drawn again in place keeps (it fires
      // `input`, never `change`) shows them too
      if (f.elements.open_in && $("#settemplate")) $("#settemplate").classList.toggle("hidden", f.elements.open_in.value !== "template");
      if (f.elements.open_in && $("#setfilelink")) $("#setfilelink").classList.toggle("hidden", f.elements.open_in.value === "none");
      if (f.elements.folder_first && f.elements.wait) f.elements.wait.disabled = !f.elements.folder_first.checked;
      const dirty = state(f) !== f.dataset.drawn, save = $(".setsave", f), cancel = $(".setcancel", f);
      // a card holding a change gets the amber edge and *n changes not saved* (§4.5 screen 16 *Settings*)
      f.classList.toggle("setunsaved", dirty);
      const said = $(".setdirty", f);
      if (said) {
        const was = JSON.parse(f.dataset.drawn || "[]"), now = JSON.parse(state(f));
        let n = Math.abs(now.length - was.length);
        now.forEach((v, i) => { if (i < was.length && v !== was[i]) n += 1; });
        n = Math.max(n, dirty ? 1 : 0);
        said.textContent = n === 1 ? "1 change not saved" : `${n} changes not saved`;
        said.hidden = !dirty;
      }
      // a card holding a reserve on a window no longer reported (TD-1680) can be saved as drawn, to clear it
      if (save) save.disabled = !dirty && !$(".setstale", f);
      if (cancel) cancel.hidden = !dirty;
      // **Send a test** sends the saved values, so not while the card holds others (§4.5a **You**: **Telegram**)
      const test = $(".settgtest", f); if (test) { test.disabled = dirty; test.title = dirty ? "save first: a test sends the saved values" : AO.help("telegram-test"); AO.offWhy($(".settgoff", f), dirty ? test.title : ""); }
      // **Make key** waits while the Push card holds changes not yet saved (§4.5a **You**: **Push**)
      const make = $(".setpushmake", f); if (make) { make.disabled = dirty || !(f.elements.push_secrets && f.elements.push_secrets.defaultValue); make.title = dirty ? "save first" : ""; AO.offWhy($(".setpushoff", f), make.title); }
      // **work** (§4.5a, §4.9b *The director works for the person*, TD-1934): *watch every* shows while the toggle is
      // ticked, so both are set in one edit, and hides again when Cancel puts the toggle back
      const dirWork = f.elements.director_work, dirWatch = $(".setdirwatch", f); if (dirWork && dirWatch) dirWatch.hidden = !dirWork.checked;
      // **delegate** and **review** (§4.5a, TD-1936, TD-1938): the delegate ticks show with work ticked, *merge paths*
      // while *merge* is ticked too, *digest at* while *digest* is picked
      const dirDelegate = $(".setdirdelegate", f); if (dirWork && dirDelegate) dirDelegate.hidden = !dirWork.checked;
      const dirMerge = f.elements.director_merge, dirPaths = $(".setdirpaths", f); if (dirMerge && dirPaths) dirPaths.hidden = !dirMerge.checked || !(dirWork && dirWork.checked);
      const dirReview = f.elements.director_review, dirDigest = $(".setdirdigest", f); if (dirReview && dirDigest) dirDigest.hidden = dirReview.value !== "digest";
    };
    // `only`, where given, the fields a save wrote: the rest keep their drawn values, so a page drawn again in place
    // keeps what is typed in them (a team row the home refused, `AO.drawAgain`)
    const drawn = (f, only) => {
      for (const el of f.elements) {
        if (only && !only.includes(el)) continue;
        if (el.type === "checkbox" || el.type === "radio") el.defaultChecked = el.checked;
        else if (el.tagName === "SELECT") for (const o of el.options) o.defaultSelected = o.selected;
        else if ("defaultValue" in el) el.defaultValue = el.value;
      }
      // the line beside a saved field is the saved value's now
      $$(".setline", f).forEach((out) => { if (!out.classList.contains("warn")) out.dataset.was = out.textContent; });
      f.dataset.drawn = state(f); settle(f);
    };
    // **weights**' **+ model** and **×** (TD-832): rows come and go, so Cancel puts back the rows as drawn
    const wrows = $("#setweights .setwrows", page);
    if (wrows) {
      wrows.dataset.drawn = wrows.innerHTML;
      const wf = wrows.closest("form");
      $(".setwadd", wf).addEventListener("click", () => {
        wrows.append($("#setwrow", wf).content.cloneNode(true));
        $$(".setweight", wrows).at(-1).querySelector("input").focus(); settle(wf);
      });
      wf.addEventListener("click", (e) => { const x = e.target.closest(".setwx"); if (x) { x.closest(".setweight").remove(); settle(wf); } });
    }
    $$("form.setcard", page).forEach((f) => {
      f.dataset.drawn = state(f); settle(f);
      const said = $(".setsaid", f); if (said) said.dataset.was = said.textContent;
      f.addEventListener("input", () => settle(f));
      f.addEventListener("change", () => settle(f));
      const cancel = $(".setcancel", f);
      if (cancel) cancel.addEventListener("click", () => {
        f.reset();
        // what the drawn values show beside them, redrawn without the handlers' side effects
        $$(".setline", f).forEach((out) => { out.textContent = out.dataset.was; out.classList.remove("warn"); });
        const said = $(".setsaid", f); if (said) { said.textContent = said.dataset.was; said.classList.remove("warn"); }
        $$(".setbalance", f).forEach((row) => {
          const on = f.elements.balance_on.checked;
          [f.elements.balance_prs, f.elements.balance_oldest, f.elements.balance_review].forEach((x) => { x.disabled = !on; });
        });
        $$(".setdayswords", f).forEach((w) => { const d = (f.elements.board_days.value || "").trim() || "7"; w.textContent = d === "7" ? "due this week" : `due within ${d} days`; });
        if (f.id === "setweights") wrows.innerHTML = wrows.dataset.drawn;
        settle(f);
      });
    });
    page.addEventListener("submit", async (e) => {
      let f = e.target.closest("form.setcard"); if (!f || !forms[f.dataset.section]) return;
      e.preventDefault();
      const since = performance.now();
      const [section, body] = forms[f.dataset.section](f);
      // a team row's value the home refused is left out of the next save until it is edited, so it does not ride
      // along on another row's and have that refused too (§4.5 *Responsiveness*, rule 3)
      const auto = section === "teams" && f.hasAttribute("data-autosave"), held = auto ? AO.teamRefused.get(f.dataset.team) || {} : {};
      Object.keys(held).forEach((k) => { if (k in body && JSON.stringify(body[k]) === held[k]) delete body[k]; else if (!(k in body)) delete held[k]; });
      const trigger = auto ? f.dataset.trigger || (f.contains(document.activeElement) && document.activeElement.name) || "" : "";
      if (auto) delete f.dataset.trigger;
      try {
        const got = await post(section, body);
        f = AO.liveOf(f) || f;  // another save's swap drew the card again while this one was out
        Object.keys(body).forEach((k) => { delete held[k]; });
        drawn(f, section === "teams" ? wrote(f, body) : null);
        const text = page.dataset.setAt ? `saved at ${page.dataset.setAt} · applies on the next tick` : "saved · applies on the next tick";
        say(f, text);
        // **flow** writes and nothing more (§4.5a, TD-356): the toast says whether Apply is needed
        const ap = (got && got.pick) || null;
        if (ap) AO.flowSet(body.team, ap);
        if (section === "you" && AO.termChan) { AO.termChan.postMessage(body.terminal); AO.setTermLook(body.terminal); }
        if (ap && f.elements.flow) f.elements.flow.dataset.was = body.flow;  // saved: a second Save does not send it again
        // the stop time is drawn in this host's clock by the server; a switch's toasts are read first
        if (section === "teams" && f.hasAttribute("data-autosave")) {
          // the team page (TD-2059): what was saved is the new baseline; a redraw never takes a field being typed in
          if (f.elements.reserve && "reserve" in body) f.elements.reserve.dataset.was = body.reserve;
          if (f.elements.on_work && body.on_work) f.elements.on_work.dataset.was = body.on_work;
          if ("balance" in body) $(".setbalance", f).dataset.was = JSON.stringify(body.balance);
          if ("schedule" in body) $(".setschedule", f).dataset.was = JSON.stringify(body.schedule);
        }
        // what the home now reads, drawn in place (§4.5 *Responsiveness*, rule 3, TD-3196): the weights with a row put
        // back at its default and the defaults marked; a team's card with its stop time in this host's clock and its
        // flow's state. Another card's edits, the scroll and the focus are kept, and the toasts stand
        // what it wrote is the weights card whole, or a team card's rows the body names; every other field keeps
        // what was typed in it, and so does one typed in since the save went out
        if (section === "spend") redrawn(f, text, f, since);
        else if (section === "teams") redrawn(f, text, wrote(f, body), since);
      } catch (err) {
        // said at the card, which keeps what was typed (§4.5 *Responsiveness*, rule 3)
        if (auto) {
          const mine = Object.keys(body).filter((k) => k !== "team" && k === rowKey(trigger));
          (mine.length ? mine : Object.keys(body).filter((k) => k !== "team")).forEach((k) => { held[k] = JSON.stringify(body[k]); });
        }
        if (auto) AO.teamSaid.set(f.dataset.team, err.message);
        say(f, err.message, true);
      } finally {
        if (auto) {
          if (Object.keys(held).length) AO.teamRefused.set(f.dataset.team, held);
          else { AO.teamRefused.delete(f.dataset.team); AO.teamSaid.delete(f.dataset.team); }
        }
      }
    });
    // a team card's field and the key of the body it is sent as (the `teams` form above)
    const rowKey = (name) => (/^balance_/.test(name) ? "balance" : /^schedule_/.test(name) ? "schedule" : name === "stops" ? "until" : name);
    const wrote = (f, body) => [...f.elements].filter((el) => el.name && rowKey(el.name) in body && rowKey(el.name) !== "team");
    // the card drawn again from the page's own read, its words said there; where the read failed, said on the card
    const redrawn = async (f, text, done, since) => {
      const at = await AO.drawAgain(f, done, since);
      const nf = at && f.id ? $(`#${CSS.escape(f.id)}`, at) : null;
      if (nf) { if (!refusedSay(nf)) say(nf, text); } else if (!at) say(f, `${text} · reload to see it drawn`);
    };
    // the team page saves each row as it is changed (§4.5a *Team page: When it runs*, TD-2059)
    $$("form[data-autosave]", page).forEach((f) => f.addEventListener("change", (e) => {
      f.dataset.trigger = e.target.name || "";
      if (e.target.name === "stops") {
        f.elements.until.hidden = e.target.value !== "at";
        if (e.target.value === "at") { if (e.target.dataset.was !== "at") f.elements.until.focus(); return; }
      }
      f.requestSubmit();
    }));
    page.addEventListener("click", async (e) => {
      const clear = e.target.closest("[data-clear='until']"); if (!clear) return;
      const f = clear.closest("form.setcard");
      const since = performance.now();
      try { await post("teams", { team: f.dataset.team, until: null }); redrawn(f, "stop time cleared", wrote(f, { until: null }), since); } catch (err) { say(f, err.message, true); }
    });
    // the Repos table's switches (§4.5 screen 16 *Repos is one table*): each saves on its own press, the cell's words
    // under its switch saying what the press changed
    $$(".setauto", page).forEach((box) => box.addEventListener("change", async () => {
      const card = box.closest("[data-repo]");
      try {
        await post("repos", { repo: card.dataset.repo, auto: box.checked });
        box.defaultChecked = box.checked;  // saved: a page drawn again in place, or Cancel, keeps it as pressed
        box.parentElement.querySelector(".setword").textContent = box.checked ? "on" : "off: by hand";
        AO.toast(`${card.dataset.repo}: promote ${box.checked ? "auto" : "by hand"} · applies on the next tick`, true);
      } catch (err) { box.checked = !box.checked; AO.toast(`not saved: ${err.message}`); }
    }));
    // **pull** (§4.5a *Settings page: Repos*, §6 *Pull*, TD-263): on every card, block or not
    $$(".setpull", page).forEach((box) => box.addEventListener("change", async () => {
      const card = box.closest("[data-repo]");
      try {
        await post("repos", { repo: card.dataset.repo, pull: box.checked });
        box.defaultChecked = box.checked;  // saved: a page drawn again in place, or Cancel, keeps it as pressed
        box.parentElement.querySelector(".setword").textContent = box.checked ? "on · read on the next pass" : "off: the checkout is left to you";
        AO.toast(`${card.dataset.repo}: pull ${box.checked ? "on" : "off"} · applies on the next pass`, true);
      } catch (err) { box.checked = !box.checked; AO.toast(`not saved: ${err.message}`); }
    }));
    // **sync** (§4.5a *Settings page: Repos*, §6 *Sync*, TD-685): on every card; the verdict is the next pass's
    $$(".setsync", page).forEach((box) => box.addEventListener("change", async () => {
      const card = box.closest("[data-repo]");
      try {
        await post("repos", { repo: card.dataset.repo, sync: box.checked });
        box.defaultChecked = box.checked;  // saved: a page drawn again in place, or Cancel, keeps it as pressed
        const read = box.parentElement.querySelector(".setsyncread");  // drawn on every row, hidden when empty
        if (read) { read.textContent = box.checked ? "" : "off"; read.hidden = box.checked; }
        AO.toast(`${card.dataset.repo}: sync ${box.checked ? "on" : "off"} · applies on the next pass`, true);
      } catch (err) { box.checked = !box.checked; AO.toast(`not saved: ${err.message}`); }
    }));
    // each repo's **swept** switch, the Repos table's column (§4.5a, TD-1091): saved on its own press, as **pull** is;
    // what sweeps the repo is the next page's reading, so the line says only what the press changed
    $$(".setsweep", page).forEach((box) => box.addEventListener("change", async () => {
      const line = box.closest(".setsweepline");
      try {
        await post("repos", { repo: line.dataset.repo, sweep: box.checked });
        box.defaultChecked = box.checked;  // saved: the card's Cancel (a form reset) keeps it as pressed
        $(".setsweepwhat", line).textContent = box.checked ? "on · what sweeps it shows on the next load" : "off";
        AO.toast(`${line.dataset.repo}: sweep ${box.checked ? "on" : "off"} · applies on the next tick`, true);
      } catch (err) { box.checked = !box.checked; AO.toast(`not saved: ${err.message}`); }
    }));
    // **Send a test** (§4.5a **You**: **Telegram**, §4.10): `notify_test` at the home, its result in words beside the button
    $$(".settgtest", page).forEach((b) => {
      b.addEventListener("click", async () => {
        const out = $(".settgsaid", b.closest("form"));
        b.disabled = true; out.textContent = "sending…"; out.classList.remove("warn");
        try {
          const got = await post("notify_test", {});
          const at = got.at ? new Date(got.at) : null, clock = at && !isNaN(at) ? at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
          out.textContent = got.sent ? `sent ${clock} — look for it on your phone` : got.result || "the send failed";
          out.classList.toggle("warn", !got.sent);
        } catch (err) { out.textContent = err.message; out.classList.add("warn"); }
        settle(b.closest("form"));
      });
    });
    // **Push** (§4.5a **You**: **Push**, §4.10 *Told on the home-screen app too*; TD-1305)
    const pf = $("form#setpush", page);
    if (pf) AO.pushCard(pf, post, () => $$("form.setcard", page).some((o) => o.dataset.drawn !== state(o)), settle);
    // *this browser* (§4.5a): what it holds, each set by its own control; Reset clears every `ao.*` key
    $$("#setbrowser [data-key]", page).forEach((dd) => {
      const v = store.get(dd.dataset.key, null);
      dd.textContent = v === null ? "not set" : typeof v === "boolean" ? (v ? "on" : "off") : String(v);
    });
    $("#setreset")?.addEventListener("click", () => {
      if (!confirm("Reset this browser? Every ao.* key this browser keeps — the theme, the folds, the filters, the pop-out windows — is cleared, and the page reloads. Nothing anywhere else changes.")) return;
      try { Object.keys(localStorage).filter((k) => k.startsWith("ao.")).forEach((k) => localStorage.removeItem(k)); } catch (e) {}
      location.reload();  // not a save: this browser's own keys, the theme among them, cleared and the page drawn under none
    });
  };
  // **Push**'s browser half (§4.10 *On and off, per device*, *Where it works*; TD-1305). Every case the switch
  // cannot work in is told before any `crypto.subtle` or `serviceWorker` call: a node draws no switch at all
  // (the server), then a secure context, iOS, the browser's support and its permission, then the key's line.
  AO.push = {
    b64url: (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""),
    fromB64url: (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (s.length % 4)) % 4)), (c) => c.charCodeAt(0)),
    // a device's id: the first 16 hex digits of the SHA-256 of its endpoint, as the home and the worker work it out
    deviceId: async (endpoint) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(endpoint)))].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16),
    labelOf: (ua) => {
      const os = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android"
        : /Mac OS X|Macintosh/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : /CrOS/.test(ua) ? "ChromeOS" : /Linux/.test(ua) ? "Linux" : "a device";
      const br = /Edg\//.test(ua) ? "Edge" : /Firefox\/|FxiOS/.test(ua) ? "Firefox" : /Chrome\/|CriOS/.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "";
      return br ? `${os} · ${br}` : os;
    },
    // the browser's own line, or "" when it can take push: `{text, href}` for the https address
    browserBlock: (w, https) => {
      const nav = w.navigator, ua = nav.userAgent || "";
      if (!w.isSecureContext) return https ? { text: "needs the https address — open ", href: https } : { text: "needs HTTPS: ao connect tailscale" };
      const ios = /iPhone|iPad|iPod/.test(ua) || (nav.platform === "MacIntel" && nav.maxTouchPoints > 1);
      if (ios) {
        const v = ua.match(/OS (\d+)_(\d+)/) || ua.match(/Version\/(\d+)\.(\d+)/);
        if (v && (Number(v[1]) < 16 || (Number(v[1]) === 16 && Number(v[2]) < 4))) return { text: "needs iOS 16.4 or later" };
        const standalone = nav.standalone === true || (w.matchMedia && w.matchMedia("(display-mode: standalone)").matches);
        if (!standalone) return { text: "add shiftlead to the home screen first (Share → Add to Home Screen), then turn this on there" };
      }
      if (!("serviceWorker" in nav) || !("PushManager" in w) || !("Notification" in w)) return { text: "this browser cannot take push" };
      if (w.Notification.permission === "denied") return { text: "notifications are blocked for this site in the browser’s settings" };
      return null;
    },
  };
  AO.pushCard = function (f, post, anyDirty, settle) {
    const me = $(".setpushme", f), why = $(".setpushwhy", f), test = $(".setpushtest", f), said = $(".setpushsaid", f);
    const key = f.dataset.key || "", block = f.dataset.block || "", serverWhy = why.textContent;
    const listed = new Set($$(".setpushdev", f).map((r) => r.dataset.id));
    let mine = null;
    const say = (text, bad) => { said.textContent = text; said.classList.toggle("warn", !!bad); };
    const tell = (b) => {
      why.textContent = b.text;
      if (b.href) { const a = document.createElement("a"); a.href = b.href; a.textContent = b.href; why.append(a); }
    };
    const current = async () => { const reg = await navigator.serviceWorker.getRegistration("/"); return reg ? reg.pushManager.getSubscription() : null; };
    // a press that lands: the card drawn again in place, its devices as the home now lists them, and its result in
    // words said there (§4.5a **Make key**; §4.5 *Responsiveness*, rule 3); where the page could not be read, said here.
    // The press writes no field the card draws (the device list and the key are the read's), so every field of the
    // card stays as typed: a secrets or a Telegram pick not yet saved is kept
    const landed = async (text) => {
      const at = await AO.drawAgain(f, null);
      const nf = at && $("form#setpush", at), now = nf && $(".setpushsaid", nf);
      if (now) { now.textContent = text; now.classList.remove("warn"); return; }
      say(`${text} · reload to see the devices`); draw();
    };
    const draw = async () => {
      const b = AO.push.browserBlock(window, f.dataset.https);
      if (b) { me.disabled = true; me.checked = false; tell(b); test.hidden = true; return; }
      const sub = await current().catch(() => null);
      const id = sub ? await AO.push.deviceId(sub.endpoint) : null;
      mine = id && listed.has(id) ? id : null;
      me.checked = !!mine; test.hidden = !mine;
      $$(".setpushdev", f).forEach((r) => {
        const it = r.dataset.id === mine;
        $(".setpushthis", r).hidden = !it; $(".setpushrm", r).hidden = it;
      });
      if (block && !mine) { me.disabled = true; why.textContent = serverWhy; return; }
      me.disabled = false;
      why.textContent = mine ? "on · lands at once, no Save" : "off · lands at once, no Save";
    };
    me.addEventListener("change", async () => {
      const on = me.checked; me.disabled = true; say(on ? "turning on…" : "turning off…");
      try {
        if (on) {
          const perm = await Notification.requestPermission();  // inside the press, as browsers require
          if (perm !== "granted") throw new Error(perm === "denied" ? "notifications are blocked for this site in the browser’s settings" : "notifications were not allowed");
          const old = await current();  // one the home does not list cannot be reused: made under an earlier key
          if (old && !listed.has(await AO.push.deviceId(old.endpoint))) await old.unsubscribe();
          const reg = await navigator.serviceWorker.register(`/sw.js?k=${encodeURIComponent(key)}`, { scope: "/" });
          await navigator.serviceWorker.ready;
          const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: AO.push.fromB64url(key) });
          const j = sub.toJSON(), ask = sub.options && sub.options.applicationServerKey;
          const got = await post("push_subscribe", { endpoint: j.endpoint, keys: j.keys, label: AO.push.labelOf(navigator.userAgent), key: ask ? AO.push.b64url(ask) : key });
          listed.add(got.id);
          landed("on");
        } else {
          // the home first: a failed post leaves the browser subscribed and listed, so the switch is pressed again
          if (mine) await post("push_unsubscribe", { id: mine });
          const sub = await current(); if (sub) await sub.unsubscribe();
          listed.delete(mine);
          landed("off");
        }
      } catch (err) { me.checked = !on; say(err.message, true); draw(); }
    });
    f.addEventListener("click", async (e) => {
      const rm = e.target.closest(".setpushrm"); if (!rm) return;
      const row = rm.closest(".setpushdev");
      if (!confirm(`Remove ${row.dataset.label}, on since ${row.dataset.since}? It is told nothing more until it is turned on there again.`)) return;
      try { await post("push_unsubscribe", { id: row.dataset.id }); listed.delete(row.dataset.id); row.remove(); say(`removed ${row.dataset.label}`); }
      catch (err) { say(err.message, true); }
    });
    test.addEventListener("click", async () => {
      test.disabled = true; say("sending…");
      try { const got = await post("notify_test", { channel: "push", device: mine }); say(got.result || (got.sent ? "sent" : "the send failed"), !got.sent); }
      catch (err) { say(err.message, true); }
      test.disabled = false;
    });
    const make = $(".setpushmake", f);
    if (make) {
      settle(f);
      make.addEventListener("click", async () => {
        make.disabled = true; say("making the key…");
        try { const got = await post("push_key", {}); landed(got.result || "the key is made"); }
        catch (err) { say(err.message, true); make.disabled = false; }
      });
    }
    const tg = f.elements.push_tg, tgline = $(".setpushtgline", f);
    const tgsay = () => { tgline.textContent = tg.value === "fallback" ? (tg.dataset.tgOn ? "only when no device took the row" : "Telegram is off: nothing is sent when push fails") : "both: each row on every channel that is on"; };
    tg.addEventListener("change", tgsay);
    draw();
  };
  function esc(t) { return String(t == null ? "" : t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
})();
