// The Flows page (design §4.9c *The Flows page*, §4.5a *Flows page*, TD-2054). The page edits the flow's parsed
// `flow.yml` in the browser; whether it flows, and the file Save writes, are always the host agent's (`flow_check`),
// so there is one check and one writer. Save and Delete go through `flow_save`, the person's own act.
(function () {
  const page = document.getElementById("flowspage");
  if (!page) return;
  const data = JSON.parse(document.getElementById("flowsdata").textContent);
  const OUT = {
    __proto__: null,
    design: ["work-pushed", "no-design-needed"],
    build: ["work-pushed", "design-needs-changing", "not-needed"],
    review: ["ship", "changes-wanted"],
  };
  // a kind's shape beside its hue on every page it is drawn (§4.5 screen 16 *A kind*, TD-2899); the hue colours the
  // shape and the edge, never a word or number
  const SHAPE = { design: "◆", build: "■", review: "◎", audit: "◔" };
  const shape = (k) => `<span class="kshape ks-${k}" aria-hidden="true">${SHAPE[k] || ""}</span>`;  // .ks-audit draws ◔ (TD-3063)
  const KIND = {
    __proto__: null,
    design: ["Design", "Writes the design for an entry and files the builds it needs."],
    build: ["Build", "Writes the code, tests or documents for an entry, on the entry's branch."],
    review: ["Review", "Reads the pushed work, whatever it holds, and gives a verdict."],
    audit: ["Audit", "Starts on a clock, looks for problems in the area its brief names, and files what it finds."],
  };
  const FIXED = ["person", "done", "merge"], CAN_MERGE = ["work-pushed", "ship"];
  const TAKES = [["", "only what other stages send it"], ["design-first", "new entries that need a design first"],
    ["other", "new entries that are ready to build"], ["any", "new entries of both those kinds"]];
  // `never` turns the audit off and has no number (§4.9c, TD-3644)
  const UNITS = [["merged-pull-requests", "merged pull requests"], ["hours", "hours"], ["days", "days"], ["never", "never"]];
  const clockOf = (every) => (every === "never" ? [every, "", "never"] : /^(\d+) (.+)$/.exec(String(every || "")) || [0, "", "days"]);
  const unitWord = (unit) => (UNITS.find((u) => u[0] === unit) || [0, unit])[1];
  // an audit's `touching:` globs, comma-separated in one box, beside a count of merged pull requests or `never` (§4.5a
  // *Flows page: Audits*, §4.9c *An audit counts the merges that touch its paths*, TD-3037)
  const touchingOf = (a) => (Array.isArray(a.touching) ? a.touching.join(", ") : "");
  // an audit's `batch:`, `fixes:`, `coverage:`, `size:` and `list:`, set in the flow's file, as one read-only line under its row, each part
  // only where its key is set (§4.5a *Flows page: Audits*, §4.9c, TD-3089); every save keeps the keys as they are
  const isObj = (v) => v && typeof v === "object" && !Array.isArray(v);
  // the older `{by: cause, max}` is read as 3 files (`flow3.OLD_BATCH_FILES`), and said in the same words
  const batchWords = (b) => {
    const n = isObj(b) ? (b.findings !== undefined ? b.findings : b.max) : undefined;
    const files = isObj(b) && b.findings === undefined && b.max !== undefined ? 3 : isObj(b) ? b.files : undefined;
    return n !== undefined && files !== undefined ? esc(`up to ${count(n, "finding")} in ${count(files, "file")} an entry`) : "batches";
  };
  // oxlint-disable-next-line complexity -- TD-3741
  const keyParts = (a) => {
    const parts = [];
    if (a.batch !== undefined) parts.push(batchWords(a.batch));
    if (isObj(a.fixes)) parts.push(`fixes${Array.isArray(a.fixes.paths) && a.fixes.paths.length ? ` <span class="mono">${esc(a.fixes.paths.join(", "))}</span>` : ""}`);
    else if (a.fixes !== undefined) parts.push("fixes");
    if (isObj(a.coverage)) parts.push(`coverage: ${Array.isArray(a.coverage.tools) ? count(a.coverage.tools.length, "tool") : "set"}`);
    else if (a.coverage !== undefined) parts.push("coverage: set");
    if (a.size !== undefined) parts.push("measures size");
    if (a.list !== undefined) parts.push(`one list, at most ${esc(a.list)}`);
    return parts;
  };
  // the `waste` brief brings one list, on a clock of days, and another standard brief drops it; rule 10 refuses the
  // keys taken off here beside `list:` (§4.5a *Flows page: Audits*, TD-3646)
  const listFor = (a, brief) => {
    if (brief === "waste") {
      a.list = 5;
      if (String(a.every).endsWith(" merged-pull-requests")) a.every = "60 days";
      ["touching", "batch", "fixes", "coverage"].forEach((k) => delete a[k]);
    } else if (((data.briefs || {}).audit || []).some((b) => b.name === brief && b.source === "standard")) delete a.list;
  };
  const keysLineOf = (a) => { const parts = keyParts(a); return parts.length ? `<div class="flsub flkeys">${parts.join(" · ")}</div>` : ""; };
  // what each registered repo's `.shiftlead.yml` sets of a built-in (§4.5a *Flows page: Audits*, TD-3178; §4.9c
  // *A repo sets a built-in flow's audits without copying it*): a read-only line per repo under the audit, in the words
  // of the audit's own, and above the rows a line per repo whose settings have a problem or could not be read
  const REPO_FILE = ".shiftlead.yml";
  const repoSetsOf = (f) => (Array.isArray(f.repo_sets) ? f.repo_sets : []);
  const repoLinesOf = (f, a) => repoSetsOf(f).map((r) => {
    const set = isObj(r.sets) ? r.sets[keyOf(a.name)] : null;
    if (!isObj(set)) return "";
    const parts = ["every", "touching", "batch", "fixes", "coverage", "size"].filter((k) => set[k] !== undefined).map((k) => {
      if (set[k] === null) return `${k} taken off`;
      if (k === "every") {
        const m = clockOf(set[k]);
        return m[2] === "never" ? "never starts" : `every ${esc(m[1])} ${esc(unitWord(m[2]))}`;
      }
      if (k !== "touching") return keyParts({ [k]: set[k] })[0];
      return `touching${touchingOf(set) ? ` <span class="mono">${esc(touchingOf(set))}</span>` : ""}`;
    });
    return `<div class="flsub flkeys flset"><b>${esc(r.repo)}</b> sets, in its ${REPO_FILE}: ${parts.join(" · ")}</div>`;
  }).join("");
  // an audit a repo adds (TD-4124) is one the server sends with its `name`: the flow draws no row for it, so it has a
  // line of its own, its model, clock and brief first and every other key it sends after them
  const repoAddedOf = (f) => repoSetsOf(f).map((r) => Object.values(isObj(r.sets) ? r.sets : {}).map((set) => {
    if (!isObj(set) || set.name === undefined) return "";
    // a part the block lacks is left out (its problem is under the flow's head)
    const { name, model, every, brief, ...rest } = set, m = clockOf(every);
    const first = [`${esc(name)}`, model && esc(String(model).replace(/^./, (c) => c.toUpperCase())),
      every && (m[2] === "never" ? "never starts" : `every ${esc(m[1])} ${esc(unitWord(m[2]))}`),
      brief && `<span class="mono">${esc(brief)}</span>`].filter(Boolean);
    const more = Object.entries(rest).map(([k, v]) => {
      if (k === "touching") return `touching <span class="mono">${esc(touchingOf(rest))}</span>`;
      if (k === "prompts") return `its permission prompts: ${esc((PROMPTS.find((p) => p[0] === v) || [0, v])[1])}`;
      return keyParts({ [k]: v })[0];
    });
    return `<div class="flsub flkeys flset flrepo"><b>${esc(r.repo)}</b> adds, in its ${REPO_FILE}: ${[...first, ...more].join(" · ")}</div>`;
  }).join("")).join("");
  const repoNotesOf = (f) => repoSetsOf(f).map((r) => {
    if (r.unread) return `<div class="flwarn flrepo">${esc(r.repo)}'s ${REPO_FILE} could not be read</div>`;
    const bad = (r.problems || []).map((p, i) => (i && p.startsWith(`${REPO_FILE}: `) ? p.slice(REPO_FILE.length + 2) : p));
    return bad.length ? `<div class="flbad flrepo">✗ ${esc(r.repo)}'s ${esc(bad.join("; "))}</div>` : "";
  }).join("");
  // a stage's or audit's `prompts` (§4.5a, §4.9c, TD-2813): whether its session keeps its permission prompts; no key is skip
  const PROMPTS = [["", "skip them"], ["ask", "ask what the tool's mode asks"], ["all", "ask every one"]];
  const CHECKED = {
    "work-pushed": "its pull request is open; its checks are green, unless a later Build stage finishes the work",
    ship: "a verdict is recorded on the latest push", "changes-wanted": "a verdict is recorded",
  };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const keyOf = (n) => String(n == null ? "" : n).trim().toLowerCase().replace(/ /g, "-");
  const words = (o) => o.replace(/-/g, " ");
  const ordinal = (n) => { const v = n % 100, s = ["th", "st", "nd", "rd"]; return n + (s[(v - 20) % 10] || s[v] || s[0]); };
  const clean = (doc) => JSON.parse(JSON.stringify(doc, (k, v) => (k.startsWith("$") ? undefined : v)));
  const idOf = (r) => `${r.place}/${r.repo || ""}/${r.name}`;
  // a flow of the person's keeps what was last saved, so its tag can say *not saved yet* until it is (§4.5 screen 16)
  const remember = (r) => { if (r.doc && r.place === "own" && r.version) { (r.doc.stages || []).forEach((s) => { s.$was = keyOf(s.name); }); r.$saved = JSON.stringify(clean(r.doc)); } };

  const S = { rows: data.flows || [], sel: null, tab: "stages", open: null, brief: null, walk: null, del: false, pending: false, seq: 0, timer: 0, check: null };
  S.rows.forEach(remember);
  const cur = () => S.rows.find((r) => idOf(r) === S.sel) || null;
  const editable = (r) => !!(r && r.place === "own" && r.doc);
  const stagesOf = (r) => (r && r.doc && Array.isArray(r.doc.stages) ? r.doc.stages : []);
  const auditsOf = (r) => (r && r.doc && Array.isArray(r.doc.audits) ? r.doc.audits : []);
  const say = (t) => { const el = document.getElementById("flowsaid"); el.textContent = t || ""; el.hidden = !t; };

  function select(r) {
    S.sel = r ? idOf(r) : null; S.tab = r && !r.doc ? "file" : "stages"; S.open = null; S.brief = null; S.walk = null; S.del = false;
    S.check = r ? { problems: r.problems || [], info: r.info || [], text: r.text || "" } : null;
    S.pending = false; S.seq++; clearTimeout(S.timer);
    if (editable(r)) ask(); // the row's saved text is not what an edit left in it: Save waits on the check of the flow as it is
  }

  // ---- a destination, as the file writes it and as the page reads it
  // oxlint-disable-next-line complexity -- TD-3741
  function nd(v) {
    if (v === undefined || v === null) return { to: "person" };
    if (typeof v === "string") return { to: FIXED.includes(v) ? v : keyOf(v) };
    const to = typeof v.to === "string" ? (FIXED.includes(v.to) ? v.to : keyOf(v.to)) : "person";
    const d = { to };
    if (Number.isInteger(v.limit) && v.limit > 0) d.limit = v.limit; // the file's value reaches innerHTML only as a number
    if (v.answers) d.answers = v.answers;
    if (v.refused !== undefined) d.refused = nd(v.refused);
    return d;
  }
  function raw(d) {
    if (d.to === "person") return d.answers && Object.keys(d.answers).length ? { to: "person", answers: d.answers } : "person";
    if (d.to === "merge") { const r = raw(d.refused || { to: "person" }); return r === "person" ? "merge" : { to: "merge", refused: r }; }
    return d.limit ? { to: d.to, limit: d.limit } : d.to;
  }
  function put(s, o, d) { const v = raw(d); if (v === "person") delete s[o]; else s[o] = v; }
  const outs = (s) => (OUT[s.does] || []).concat("other");
  // oxlint-disable-next-line complexity -- TD-3741
  function renameIn(v, old, now) {
    if (typeof v === "string") return keyOf(v) === old && !FIXED.includes(v) ? now : v;
    if (!v || typeof v !== "object") return v;
    const out = { ...v };
    if (typeof out.to === "string" && !FIXED.includes(out.to) && keyOf(out.to) === old) out.to = now;
    if (out.refused !== undefined) out.refused = renameIn(out.refused, old, now);
    if (out.answers) out.answers = Object.fromEntries(Object.entries(out.answers).map(([k, a]) => [k, keyOf(a) === old ? now : a]));
    return out;
  }

  // ---- the check is the host agent's
  function ask() {
    clearTimeout(S.timer); S.pending = true; S.seq++; // a reply already on its way is for the flow before this edit
    S.timer = setTimeout(run, 200);
  }
  // oxlint-disable-next-line complexity -- TD-3741
  async function run() {
    const r = cur(); if (!r || !r.doc) return;
    const seq = ++S.seq;
    try {
      const got = await post("/api/flows/check", { name: r.name, doc: clean(r.doc), version: r.version || null });
      if (seq !== S.seq) return;
      S.check = { problems: got.problems || [], info: got.info || [], text: got.text || "" };
      r.problems = S.check.problems; // the list's dot follows the check (§4.5a)
    } catch (e) {
      if (seq !== S.seq) return;
      S.check = { problems: [`the check did not answer: ${e.message}`], info: [], text: S.check ? S.check.text : "" };
    }
    S.pending = false; render();
  }
  // a Save or a Delete is a press, timed by the page as `control` (§4.5 *Responsiveness*, TD-3191), its answer drawn
  // right after `post` returns; the check the page asks for on each edit is no press and is not timed
  async function post(path, body, control) {
    const go = async (send) => {
      const res = await send(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      if (!res.ok) { let t = res.statusText; try { t = (await res.json()).detail || t; } catch (e) { /* the status says it */ } throw new Error(t); }
      return res.json();
    };
    const timed = control && typeof window !== "undefined" && window.AO && window.AO.timePress;  // app.js's clock, where loaded
    return timed ? window.AO.timePress(control, (clock) => go(clock.fetch)) : go(fetch);
  }
  // A walk holds stage indexes, so any edit of the flow ends it.
  const touched = () => { S.walk = null; say(""); ask(); render(); };

  // A problem is drawn on the row it is about, in the check's words: `<name>: \`<outcome>…`.
  function problemsOf(name) { const at = `${name}: `; return (S.check ? S.check.problems : []).filter((p) => p.startsWith(at)).map((p) => p.slice(at.length)); }
  const outcomeOf = (msg) => { const m = /^`([a-z-]+)/.exec(msg); return m ? m[1] : null; };

  // ---- the left column: each flow a strip of its stages in their kinds' hues and shapes (§4.5 screen 16)
  const count = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
  const sizeOf = (r) => (r.doc ? [count(stagesOf(r).length, "stage"), auditsOf(r).length ? count(auditsOf(r).length, "audit") : ""].filter(Boolean).join(", ") : "first shape");
  const stripOf = (r) => `<span class="flstrip" aria-hidden="true">${stagesOf(r).map((s) => `<span class="kshape ks-${OUT[s.does] ? s.does : "build"} k-${OUT[s.does] ? s.does : "build"}">${SHAPE[OUT[s.does] ? s.does : "build"]}</span>`).join("")}${auditsOf(r).map(() => `<span class="kshape ks-audit k-audit">${SHAPE.audit}</span>`).join("")}</span>`;
  const badDot = '<span class="dot" title="has problems"><span aria-hidden="true">!</span><span class="sr-only">problems</span></span>';
  const palette = (f) => {
    const after = stagesOf(f)[openIdx(f)];
    return `<div class="flpal"><h4>Kinds of stage</h4><p class="note">Click one to add a stage${after ? ` after <b>${esc(after.name)}</b>` : ""}, or drag it to where it belongs.</p>`
      + ["design", "build", "review"].map((k) => `<button type="button" class="pal k-${k}" draggable="true" data-pal="${k}" data-fl="palette" data-k="${k}">${shape(k)} ${KIND[k][0]}<small>${esc(KIND[k][1])}</small></button>`).join("") + "</div>";
  };
  function drawList() {
    const f = cur();
    const item = (r) => `<button type="button" class="fl${r === f ? " on" : ""}" data-fl="pick" data-id="${esc(idOf(r))}"${r === f ? ' aria-current="true"' : ""}><span class="flrow1"><span class="mono">${esc(r.name)}</span>${(r.problems || []).length ? badDot : ""}${stripOf(r)}</span><small>${r.place === "repo" ? `${esc(r.repo)} · ` : ""}${esc(sizeOf(r))}</small></button>`;
    const of = (p) => S.rows.filter((r) => r.place === p);
    const newBtn = `<button type="button" class="btn sm ghost" data-fl="new" title="${esc(AO.help("flows-new"))}">+ New flow</button>`;
    // on a phone and in the middle the list is a pick above the page, a failing flow's option marked (§4.5 screen 16)
    const opt = (r) => `<option value="${esc(idOf(r))}"${r === f ? " selected" : ""}>${esc(r.name)}${r.place === "repo" ? ` (${esc(r.repo)})` : ""}${(r.problems || []).length ? " · problems" : ""}</option>`;
    const group = (label, rs) => (rs.length ? `<optgroup label="${label}">${rs.map(opt).join("")}</optgroup>` : "");
    let h = `<div class="flpick"><select class="input" id="flpick" data-fl="pickopt" aria-label="Flow">${group("Built in", of("builtin"))}${group("Yours", of("own"))}${group("In a repo", of("repo"))}</select>${newBtn}</div>`;
    h += '<div class="flitems"><h4>Built in</h4>' + of("builtin").map(item).join("");
    h += "<h4>Yours</h4>" + (of("own").map(item).join("") || '<p class="note">None yet. <b>Copy</b> a built-in flow to change it, or start a new one.</p>');
    if (of("repo").length) h += "<h4>In a repo</h4>" + of("repo").map(item).join("");
    h += newBtn;
    if (editable(f)) h += palette(f);
    document.getElementById("fllist").innerHTML = `${h}</div>`;
  }
  const openIdx = (f) => { const n = stagesOf(f).length; return S.open === null || S.open >= n ? n - 1 : S.open; };

  // ---- a Next says its direction and names the stage by its name (§4.5 screen 16)
  const idxOf = (f, key) => stagesOf(f).findIndex((y) => keyOf(y.name) === key);
  function dirOf(f, si, to) {
    if (to === "person") return ["→", "you"];
    if (to === "merge") return ["⊣", "merge"];
    const j = idxOf(f, to);
    return j < 0 ? ["?", "missing"] : j > si ? ["↓", "on"] : ["↑", "back"];
  }
  const arrow = (f, si, to) => { const [g, t] = dirOf(f, si, to); return `<span class="fldir" title="${t}" aria-label="${t}">${g}</span>`; };
  const nameOf = (f, to) => { const j = idxOf(f, to); return j < 0 ? `${to} (missing)` : stagesOf(f)[j].name; };
  const limWords = (n) => `up to <b>${n}</b> times, then you`;

  function nextCell(f, s, si, o, msg) {
    const d = nd(s[o]);
    if (!editable(f)) {
      const name = (x) => (x.to === "person" ? `${arrow(f, si, "person")} <span class="flyou">you</span>` : x.to === "merge" ? `${arrow(f, si, "merge")} <b class="flmerge">merge it</b>` : `${arrow(f, si, x.to)} <span class="flkey">${esc(nameOf(f, x.to))}</span>`);
      const lim = (x) => (x.limit ? `<small>${limWords(x.limit)}</small>` : "");
      const ans = (x) => (x.answers ? `<small>answers: ${Object.entries(x.answers).map(([l, a]) => `${esc(l)} → ${esc(nameOf(f, keyOf(a)))}`).join(", ")}</small>` : "");
      if (d.to === "merge") { const e = d.refused || { to: "person" }; return `<span class="flnext">${name(d)}</span><small>if the merge is refused: ${name(e)}</small>${lim(e)}${ans(e)}`; }
      return `<span class="flnext">${name(d)}</span>${lim(d)}${ans(d)}`;
    }
    const pick = (x, sub) => {
      const opts = [["person", "you"]];
      if (!sub && CAN_MERGE.includes(o)) opts.push(["merge", "merge it"]);
      stagesOf(f).forEach((y, j) => { const k = keyOf(y.name); opts.push([k, j === si ? "this stage again, with a fresh session" : k]); });
      if (!opts.some(([v]) => v === x.to)) opts.push([x.to, `${x.to} (missing)`]);
      let h = `<span class="flnext">${arrow(f, si, x.to)}<select id="nx-${si}-${o}-${sub}" class="input${msg ? " bad" : ""}" data-fl="dest" data-si="${si}" data-o="${o}" data-sub="${sub}" aria-label="${sub ? "If the merge is refused" : `Next for ${words(o)}`}">` + opts.map(([v, t]) => `<option value="${esc(v)}"${v === x.to ? " selected" : ""}>${esc(t)}</option>`).join("") + "</select>";
      if (!FIXED.includes(x.to)) h += `<span class="fllim">up to <input type="number" min="1" class="input" id="lm-${si}-${o}-${sub}" data-fl="limit" data-si="${si}" data-o="${o}" data-sub="${sub}" value="${x.limit || ""}" aria-label="Limit"> ${x.limit ? "times, then you" : "times (no limit)"}</span>`;
      h += "</span>";
      if (x.to === "person") h += answersEdit(f, x, si, o, sub);
      return h;
    };
    return d.to === "merge" ? `${pick(d, 0)}<small>if the merge is refused:</small>${pick(d.refused || { to: "person" }, 1)}` : pick(d, 0);
  }
  // A move to the person can offer answers that each name a stage (§4.9c *Where an outcome goes*).
  function answersEdit(f, x, si, o, sub) {
    const rows = Object.entries(x.answers || {}).map(([label, to], n) => {
      const key = keyOf(to), names = stagesOf(f).map((y) => keyOf(y.name));
      const opts = names.includes(key) ? names : [...names, key];
      return `<span class="flans"><input class="input" id="al-${si}-${o}-${sub}-${n}" data-fl="anslabel" data-si="${si}" data-o="${o}" data-sub="${sub}" data-n="${n}" value="${esc(label)}" aria-label="Answer"><select class="input" id="at-${si}-${o}-${sub}-${n}" data-fl="ansto" data-si="${si}" data-o="${o}" data-sub="${sub}" data-n="${n}" aria-label="Where this answer goes">${opts.map((k) => `<option value="${esc(k)}"${k === key ? " selected" : ""}>${esc(k)}</option>`).join("")}</select><button type="button" class="fllink" data-fl="ansdel" data-si="${si}" data-o="${o}" data-sub="${sub}" data-n="${n}" aria-label="Remove this answer">remove</button></span>`;
    }).join("");
    return `${rows}<small><button type="button" class="fllink" data-fl="ansadd" data-si="${si}" data-o="${o}" data-sub="${sub}">+ an answer that names a stage</button></small>`;
  }
  const getSub = (s, o, sub) => { const d = nd(s[o]); return sub ? d.refused || { to: "person" } : d; };
  const setSub = (s, o, sub, x) => { if (!sub) return put(s, o, x); const d = nd(s[o]); d.refused = x; put(s, o, d); };

  // oxlint-disable-next-line complexity -- TD-3741
  function briefPanel(f, x, kind, at) {
    const offered = (data.briefs || {})[kind] || [], ro = !editable(f);
    const name = x.brief || (kind === "audit" ? "" : kind);
    const b = offered.find((o) => o.name === name);
    let h = '<div class="flbrief"><b>What the session is told</b> ';
    if (ro) h += `<span class="note">${esc(name || "no brief")}</span>`;
    else {
      const list = b || !name ? offered : [...offered, { name, source: "this flow's" }];
      h += `<select class="input" id="bp-${at}" data-fl="bpick" data-at="${at}" aria-label="Brief">${name ? "" : '<option value="" selected disabled>choose a brief</option>'}${list.map((o) => `<option value="${esc(o.name)}"${o.name === name ? " selected" : ""}>${esc(o.name)}${o.source === "own" ? " (yours)" : o.source === "standard" ? "" : " (this flow's)"}</option>`).join("")}</select> <a class="fllink" href="/briefs">all briefs</a>`;
    }
    h += b ? `<pre>${esc(b.text)}</pre>` : name ? '<p class="note">This brief is in the flow\'s own directory.</p>' : "";
    if (ro) h += x.also ? `<p><b>Also:</b> ${esc(x.also)}</p>` : "";
    else h += `<p><b>Also</b> <span class="note">added after the brief, for this ${kind === "audit" ? "audit" : "stage"} only</span></p><textarea class="input" id="also-${at}" data-fl="also" data-at="${at}" aria-label="Also">${esc(x.also || "")}</textarea>`;
    return `${h}</div>`;
  }

  function modelPick(f, x, id, at) {
    if (!editable(f)) return `<span class="mono">${esc(x.model)}</span>`;
    const ms = data.models || [], list = ms.includes(x.model) || !x.model ? ms : [...ms, x.model];
    return `<select class="input mono" id="${id}" data-fl="model" data-at="${at}" aria-label="Model">${x.model ? "" : '<option value="" selected disabled>choose</option>'}${list.map((m) => `<option${m === x.model ? " selected" : ""}>${esc(m)}</option>`).join("")}</select>`;
  }

  function promptsPick(f, x, id, at) {
    const now = x.prompts || "", known = PROMPTS.find((p) => p[0] === now) || [now, now];
    if (!editable(f)) return esc(known[1]);
    const list = PROMPTS.some((p) => p[0] === now) ? PROMPTS : [...PROMPTS, known];
    return `<select class="input" id="${id}" data-fl="prompts" data-at="${at}" aria-label="Prompts">${list.map(([v, t]) => `<option value="${esc(v)}"${v === now ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
  }
  const briefLink = (at) => `<button type="button" class="fllink" data-fl="brief" data-at="${at}"${S.brief === at ? ' aria-expanded="true"' : ""}>${S.brief === at ? "hide brief" : "brief"}</button>`;
  const ONLY = "runs only when the work touches protected files; otherwise passed as ship, with no session";

  // A stage's card: one head line, then its outcomes at the card's full width (§4.5 screen 16). What is the default is
  // said once, in the legend: *Takes* is drawn only on a way in, *Runs* only where it is not every time.
  // oxlint-disable-next-line complexity -- TD-3741
  function stageCard(f, s, si, num) {
    const ro = !editable(f), k = OUT[s.does] ? s.does : "build", at = `s${si}`, errs = problemsOf(s.name);
    let h = `<section class="flrec k-${k}${ro ? "" : " edit"}${errs.length ? " err" : ""}${!ro && openIdx(f) === si ? " open" : ""}" data-drop="${si}" aria-label="${esc(s.name)}"><div class="flsh">`;
    h += `<span class="flnum">${shape(k)}${num}</span>`;
    if (ro) h += `<b class="nm">${esc(s.name)}</b>`;
    else h += `<input type="text" class="input nm" id="sn-${si}" data-fl="sname" data-si="${si}" value="${esc(s.name)}" aria-label="Stage name">`;
    h += `<span class="slug">${esc(keyOf(s.name))}</span>`;
    if (!ro) h += `<span class="flmove"><button type="button" data-fl="up" data-si="${si}" aria-label="Move up" title="Move up">▲</button><button type="button" data-fl="down" data-si="${si}" aria-label="Move down" title="Move down">▼</button></span>`;
    h += '<span class="grow"></span>';
    if (ro) h += `<span class="flon">${esc(KIND[k][0])} on <span class="mono">${esc(s.model)}</span></span>`;
    h += briefLink(at);
    if (!ro) h += `<button type="button" class="fllink danger" data-fl="delstage" data-si="${si}">Remove stage</button>`;
    h += "</div>";
    if (ro) {
      const notes = [];
      if (s.takes) notes.push(`▸ takes ${esc((TAKES.find((t) => t[0] === s.takes) || [0, s.takes])[1])}`);
      if (s["only-when"]) notes.push(ONLY);
      if (s.prompts) notes.push(`its permission prompts: ${esc((PROMPTS.find((p) => p[0] === s.prompts) || [0, s.prompts])[1])}`);
      if (notes.length) h += `<div class="flsub">${notes.map((n) => `<div>${n}</div>`).join("")}</div>`;
    } else {
      h += `<div class="flfields"><label>Does ${`<select class="input" id="sk-${si}" data-fl="kind" data-si="${si}" aria-label="Kind of work">${["design", "build", "review"].map((x) => `<option value="${x}"${x === s.does ? " selected" : ""}>${KIND[x][0]}</option>`).join("")}</select>`}</label>`;
      h += `<label>Model ${modelPick(f, s, `sm-${si}`, at)}</label>`;
      const can = k === "review" ? [""] : ["", "design-first", "other", "any"], now = s.takes || "";
      const tk = TAKES.filter((t) => can.includes(t[0]) || t[0] === now);
      h += `<label>Takes ${tk.length < 2 ? `<span>${esc((TAKES.find((t) => t[0] === now) || [0, now])[1])}</span>` : `<select class="input" id="st-${si}" data-fl="takes" data-si="${si}" aria-label="Takes">${tk.map(([v, t]) => `<option value="${v}"${v === now ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>`}</label>`;
      if (k === "review") {
        const on = s["only-when"] ? "protected-files" : "", opts = [["", "every time"], ["protected-files", "only when the work touches protected files"]];
        h += `<label>Runs <select class="input" id="so-${si}" data-fl="only" data-si="${si}" aria-label="Runs">${opts.map(([v, t]) => `<option value="${v}"${v === on ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
      }
      h += `<label>Prompts ${promptsPick(f, s, `sp-${si}`, at)}</label></div>`;
    }
    if (S.brief === at) h += `<div class="flpad">${briefPanel(f, s, k, at)}</div>`;
    h += '<div class="flouts"><div class="flhrow" aria-hidden="true"><span>Outcome</span><span>Checked first</span><span>Next</span></div>';
    const placed = new Set();
    outs(s).forEach((o) => {
      const e = errs.find((m) => outcomeOf(m) === o);
      errs.forEach((m) => { if (outcomeOf(m) === o) placed.add(m); });
      h += `<div class="flerow${e ? " err" : ""}${o === "other" ? " quiet" : ""}"><span class="oc">${esc(words(o))}</span><span class="ck">${esc(CHECKED[o] || "a reason is given")}</span><span class="to">${nextCell(f, s, si, o, e)}</span>${e ? `<span class="flwhy">${esc(e)}</span>` : ""}</div>`;
    });
    errs.filter((m) => !placed.has(m)).forEach((m) => { h += `<div class="flwhy">${esc(m)}</div>`; });
    return `${h}</div></section>`;
  }

  // Audits are one card under the stages, a row each (§4.5 screen 16).
  // oxlint-disable-next-line complexity -- TD-3741
  function auditRow(f, a, ai) {
    const ro = !editable(f), at = `a${ai}`, errs = problemsOf(a.name), m = clockOf(a.every), off = m[2] === "never";
    let h = `<div class="flarow${errs.length ? " err" : ""}"><div class="flsh"><span class="flnum">${shape("audit")}</span>`;
    h += ro ? `<b class="nm">${esc(a.name)}</b>` : `<input type="text" class="input nm" id="an-${ai}" data-fl="aname" data-ai="${ai}" value="${esc(a.name)}" aria-label="Audit name">`;
    if (ro) {
      h += `<span class="flon">on <span class="mono">${esc(a.model)}</span></span><span class="flon">${off ? "<b>never</b>" : `every <b>${esc(m[1])}</b> ${esc(unitWord(m[2]))}`}</span>`;
      if (m[2] === "merged-pull-requests" && touchingOf(a)) h += `<span class="flon">touching <span class="mono">${esc(touchingOf(a))}</span></span>`;
      if (a.prompts) h += `<span class="flon">its permission prompts: ${promptsPick(f, a, "", at)}</span>`;
      h += `<span class="grow"></span>${briefLink(at)}</div>`;
    } else {
      h += `<span class="grow"></span>${briefLink(at)}<button type="button" class="fllink danger" data-fl="delaudit" data-ai="${ai}">Remove audit</button></div>`;
      h += `<div class="flfields"><label>Model ${modelPick(f, a, `am-${ai}`, at)}</label><label>${off ? "Starts" : `Starts every <input type="number" min="1" class="input" id="ae-${ai}" data-fl="every" data-ai="${ai}" value="${esc(m[1])}" aria-label="Every">`} <select class="input" id="au-${ai}" data-fl="unit" data-ai="${ai}" aria-label="Unit">${UNITS.map(([v, t]) => `<option value="${v}"${v === m[2] ? " selected" : ""}>${t}</option>`).join("")}</select></label>${m[2] === "merged-pull-requests" ? `<label class="fltouchrow">touching <input type="text" class="input mono fltouch" id="at-${ai}" data-fl="touching" data-ai="${ai}" value="${esc(touchingOf(a))}" placeholder="every file" aria-label="Touching"></label>` : ""}<label>Prompts ${promptsPick(f, a, `ap-${ai}`, at)}</label></div>`;
    }
    h += keysLineOf(a) + repoLinesOf(f, a);
    if (S.brief === at) h += `<div class="flpad">${briefPanel(f, a, "audit", at)}</div>`;
    errs.forEach((e) => { h += `<div class="flwhy">${esc(e)}</div>`; });
    return `${h}</div>`;
  }

  // ---- the path: the team page's route map, derived the same way (§4.9d *The route map draws the flow as lines*,
  // `flow3.route_lines`): a line per way in, following work pushed (a design or build stage) or ship (a review stage)
  // until merge, you or a stage already on the line; a stage on no line is on a last line. It shows; it is no control.
  const HEADS = { "design-first": "Entries that need a design first", other: "Entries ready to build", any: "Every entry" };
  const mainOut = (s) => (s.does === "review" ? "ship" : "work-pushed");
  function routeLines(f) {
    const rows = new Map(stagesOf(f).map((s) => [keyOf(s.name), s]));
    const out = [];
    rows.forEach((row, key) => {
      const head = HEADS[String(row.takes)];
      if (!head) return;
      const stops = [];
      let end = null, back = null, at = key;
      while (rows.has(at)) {
        stops.push(at);
        const to = nd(rows.get(at)[mainOut(rows.get(at))]).to;
        if (to === "merge" || to === "person") { end = to === "merge" ? "merged" : "you"; break; }
        if (stops.includes(to)) { end = "back"; back = to; break; }
        at = to;
      }
      out.push({ head, stops, end, back });
    });
    const placed = new Set(out.flatMap((l) => l.stops));
    const rest = [...rows.keys()].filter((k) => !placed.has(k));
    if (rest.length) out.push({ head: "Reached only by other outcomes", stops: rest, end: null, back: null });
    return out;
  }
  // a stop's outcome that names this or an earlier stop on its line is a note on the stop it leaves
  function backNotes(f, line, i) {
    const s = stagesOf(f)[idxOf(f, line.stops[i])], seen = line.stops.slice(0, i + 1), notes = [];
    outs(s).forEach((o) => {
      const d = nd(s[o]);
      if (o === mainOut(s) && (d.to === "merge" || line.end === "back")) return; // the line's own end says it
      if (seen.includes(d.to)) notes.push(`${esc(words(o))} <span class="fldir">↩</span> ${esc(nameOf(f, d.to))}${d.limit ? ` <span class="fllimx">×${d.limit}</span>` : ""}`);
    });
    return notes;
  }
  function drawPath(f, ring) {
    const lines = routeLines(f);
    if (!lines.length) return "";
    let h = '<div class="flpath" role="group" aria-label="The path">';
    lines.forEach((line) => {
      h += `<div class="flline"><div class="note">${esc(line.head)}</div><ol class="flstops">`;
      line.stops.forEach((key, i) => {
        const j = idxOf(f, key), s = stagesOf(f)[j], k = OUT[s.does] ? s.does : "build";
        h += `<li class="flstop k-${k}${s["only-when"] ? " maybe" : ""}${ring && ring.si === j ? " ring" : ""}"><b>${shape(k)} ${esc(s.name)}</b><span class="mono">${esc(s.model)}</span>`;
        if (s["only-when"]) h += '<span class="note">only for protected files</span>';
        h += backNotes(f, line, i).map((n) => `<span class="flstopn">${n}</span>`).join("") + "</li>";
      });
      if (line.end === "merged") {
        const last = stagesOf(f)[idxOf(f, line.stops[line.stops.length - 1])], r = nd(last[mainOut(last)]).refused || { to: "person" };
        const note = r.to === "person" ? "" : `<span class="flstopn">refused <span class="fldir">↩</span> ${esc(nameOf(f, r.to))}${r.limit ? ` <span class="fllimx">×${r.limit}</span>` : ""}</span>`;
        h += `<li class="flstop flend merged${ring && ring.merge ? " ring" : ""}"><b>merged</b>${note}</li>`;
      } else if (line.end === "you") h += '<li class="flstop flend you"><b>you</b></li>';
      else if (line.end === "back") h += `<li class="flstop flend backto"><b><span class="fldir">↩</span> ${esc(nameOf(f, line.back))}</b></li>`;
      h += "</ol></div>";
    });
    return `${h}</div>`;
  }
  // each kind's description once, and the defaults said once, above the stages (§4.5 screen 16)
  function legend(f) {
    const kinds = ["design", "build", "review"].filter((k) => stagesOf(f).some((s) => s.does === k));
    let h = '<div class="fllegend">' + kinds.map((k) => `<div class="k-${k}">${shape(k)} <b>${KIND[k][0]}</b> ${esc(KIND[k][1].replace(/^./, (c) => c.toLowerCase()))}</div>`).join("");
    h += '<div class="note">A stage takes only what other stages send it, and runs every time, unless its card says otherwise. <b>×3</b>: up to 3 times, then the entry comes to you. <b>other</b>, on every stage: none of its outcomes fits.</div>';
    return `${h}</div>`;
  }

  function drawStages(f) {
    let h = `<div class="flpanel">${drawPath(f, null)}${legend(f)}</div>`;
    h += stagesOf(f).map((s, i) => stageCard(f, s, i, i + 1)).join("");
    if (editable(f)) h += `<div class="fladd">${palette(f)}<select class="input" id="addst" data-fl="addstage" aria-label="Add a stage"><option value="">+ Add a stage</option>${["design", "build", "review"].map((k) => `<option value="${k}">${KIND[k][0]}</option>`).join("")}</select></div>`;
    h += '<h3 class="flsec">Audits</h3><p class="note">Each starts on its own clock, looks where its brief says, and files what it finds as new entries. It takes no entry through the stages above.</p>';
    h += repoNotesOf(f);
    const rows = auditsOf(f).map((a, i) => auditRow(f, a, i)).join("");
    h += rows ? `<section class="flaudits k-audit" aria-label="Audits">${rows}</section>` : '<p class="note">None.</p>';
    h += repoAddedOf(f);
    if (editable(f)) h += '<p><button type="button" class="btn sm" data-fl="addaudit">+ Add an audit</button></p>';
    return h;
  }

  // *Does it flow?* is a band under the flow's head (§4.5 screen 16)
  function drawChecks(f) {
    const c = S.check || { problems: [], info: [] };
    const warns = c.info.filter((i) => i.startsWith("warning: ")).map((i) => i.slice(9));
    const rest = c.info.filter((i) => !i.startsWith("warning: ") && !/goes to the person on|an entry goes to the person after|an audit on its clock/.test(i));
    let asks = 0;
    stagesOf(f).forEach((s) => outs(s).forEach((o) => { const d = nd(s[o]); if (d.to === "person" || (d.to === "merge" && (!d.refused || d.refused.to === "person"))) asks++; }));
    const bad = c.problems.length;
    let h = `<div class="flband ${bad ? "bad" : "ok"}" role="region" aria-label="Does it flow?">`;
    h += bad ? c.problems.map((p) => `<div class="flbad">✗ ${esc(p)}</div>`).join("") : '<div><b class="flok">✓ It flows</b> <span class="note">Every Next names a stage that exists, every loop has a limit, all pushed work can reach a merge or you, and every kind of entry has one way in.</span></div>';
    h += warns.map((w) => `<div class="flwarn">! ${esc(w)}</div>`).join("") + rest.map((i) => `<div class="note">${esc(i)}</div>`).join("");
    if (f.doc) h += `<div class="flasks"><b>${asks}</b> outcome${asks === 1 ? " comes" : "s come"} to you</div>`;
    return `${h}</div>`;
  }
  const capOf = (f) => (f.doc && Number.isInteger(f.doc["max-moves"]) ? f.doc["max-moves"] : data.max_moves || 25);
  const unsaved = (f) => editable(f) && (!f.version || f.$saved !== JSON.stringify(clean(f.doc)));

  // ---- Walk an entry: a simulation in the page, writing nothing (§4.5a)
  function walkStart(f, kind, ai) {
    if (kind === "clock") { const a = auditsOf(f)[ai]; S.walk = { kind, ai, moves: 0, counts: {}, log: [`The clock of <b>${esc(a.name)}</b> comes round. A fresh ${esc(a.model)} session starts a run; it holds no entry.`], at: "audit" }; return; }
    const i = stagesOf(f).findIndex((s) => s.takes === kind || s.takes === "any");
    S.walk = { kind, si: i, moves: 0, counts: {}, log: [], at: i < 0 ? "none" : "stage" };
    if (i >= 0) S.walk.log.push(`A new entry starts in <b>${esc(stagesOf(f)[i].name)}</b>. A fresh ${esc(stagesOf(f)[i].model)} session takes it.`);
  }
  function walkGo(f, d, label, k) {
    const w = S.walk, idx = stagesOf(f).findIndex((s) => keyOf(s.name) === d.to);
    if (d.to === "person" || idx < 0) { w.at = "you"; w.asker = w.si; w.blocked = null; w.answers = d.answers || null; w.log.push(`${label}. The entry waits for <b>you</b>, with a question on your Queue.`); return; }
    w.counts[k] = (w.counts[k] || 0) + 1; w.moves++;
    if (d.limit && w.counts[k] > d.limit) { w.at = "you"; w.asker = w.si; w.blocked = idx; w.blockedKey = k; w.answers = null; w.log.push(`${label}, for the ${ordinal(w.counts[k])} time. The limit is ${d.limit}, so the entry comes to <b>you</b>.`); return; }
    if (w.moves > capOf(f)) { w.at = "you"; w.asker = w.si; w.blocked = idx; w.blockedKey = k; w.answers = null; w.log.push(`${label}. That is move ${w.moves}, past the total cap of ${capOf(f)}, so the entry comes to <b>you</b>.`); return; }
    w.si = idx; w.at = "stage"; const n = stagesOf(f)[idx];
    w.log.push(`${label}. The entry moves to <b>${esc(n.name)}</b>${d.limit ? ` (${w.counts[k]} of ${d.limit})` : ""}. A fresh ${esc(n.model)} session takes it.`);
  }
  function walkStep(f, o, skipped) {
    const w = S.walk, s = stagesOf(f)[w.si], d = nd(s[o]);
    const label = skipped ? `No protected file is touched, so ${esc(s.name)} is passed without a session` : `${esc(s.name)}: ${esc(words(o))}`;
    if (d.to === "merge") { w.at = "merge"; w.pend = o; w.log.push(`${label}. The merge is tried: the checks are run again on what is there now.`); return; }
    walkGo(f, d, label, `${w.si}|${o}`);
  }
  // the same path with the entry's stop ringed, and its log as a rail ending in the question (§4.5 screen 16)
  // oxlint-disable-next-line complexity -- TD-3741
  function drawWalk(f) {
    const w = S.walk;
    let h = '<div class="flwalk"><div class="btns">Start a new entry: <button type="button" class="btn sm" data-fl="wstart" data-k="other">ready to build</button><button type="button" class="btn sm" data-fl="wstart" data-k="design-first">needs a design first</button></div>';
    if (auditsOf(f).some((a) => a.every !== "never")) h += `<div class="btns">Or let an audit's clock come round: ${auditsOf(f).map((a, i) => a.every === "never" ? "" : `<button type="button" class="btn sm" data-fl="wstart" data-k="clock" data-ai="${i}">${esc(a.name)}</button>`).join("")}</div>`;
    if (!w) return `${h}${drawPath(f, null)}<p class="note">Pick a kind of entry, then choose each outcome to see where the flow sends it.</p></div>`;
    let q = "";
    if (w.at === "none") q = "<p>No stage takes that kind of entry.</p>";
    else if (w.at === "done") q = '<p class="flok">Done.</p>';
    else if (w.at === "audit") q = '<p>The run ends as:</p><div class="btns"><button type="button" class="btn sm" data-fl="wclock" data-k="findings">findings filed</button><button type="button" class="btn sm" data-fl="wclock" data-k="nothing">nothing found</button><button type="button" class="btn sm ghost" data-fl="wclock" data-k="other">other</button></div>';
    else if (w.at === "you") {
      const stages = stagesOf(f);
      const buttons = w.answers ? Object.entries(w.answers).map(([l, a]) => `<button type="button" class="btn sm" data-fl="wpick" data-k="${esc(keyOf(a))}" data-l="${esc(l)}">Answer: ${esc(l)}</button>`).join("") : w.kind === "clock" ? "" : `<button type="button" class="btn sm" data-fl="wanswer">${w.blocked !== null && w.blocked !== undefined ? `Carry on: on to ${esc(stages[w.blocked].name)}` : `Answer: back to ${esc(stages[w.asker].name)}`}</button>`;
      q = `<p>Waiting for <span class="flyou">you</span>.</p><div class="btns">${buttons}${w.kind === "clock" ? "" : '<button type="button" class="btn sm" data-fl="wmerged">I merged the pull request</button>'}</div>`;
    } else if (w.at === "merge") q = '<p>Merging the pull request. It ends as:</p><div class="btns"><button type="button" class="btn sm" data-fl="wmerge" data-k="ok">merged</button><button type="button" class="btn sm" data-fl="wmerge" data-k="no">refused: it changed since the verdict, is red, or conflicts</button></div>';
    else {
      const s = stagesOf(f)[w.si];
      q = `<p>Now in <b>${esc(s.name)}</b> on <span class="mono">${esc(s.model)}</span>, doing ${esc((KIND[s.does] || [s.does])[0])}. It ends as:</p><div class="btns">${(OUT[s.does] || []).map((o) => `<button type="button" class="btn sm" data-fl="wout" data-o="${o}">${esc(words(o))}</button>`).join("")}<button type="button" class="btn sm ghost" data-fl="wout" data-o="other">other</button>${s["only-when"] ? '<button type="button" class="btn sm ghost" data-fl="wout" data-o="ship" data-skip="1">no protected file is touched</button>' : ""}</div>`;
    }
    if (w.kind !== "clock") h += drawPath(f, { si: w.at === "stage" ? w.si : -1, merge: w.at === "merge" || w.at === "done" });
    h += `<ol class="flrail">${w.log.map((l) => `<li>${l}</li>`).join("")}<li class="flq">${q}</li></ol>`;
    const pct = Math.min(100, Math.round((100 * w.moves) / capOf(f)));
    return `${h}<p class="note flused"><span class="flbar" aria-hidden="true"><span style="width:${pct}%"></span></span><b>${w.moves}</b> of ${capOf(f)} moves used. A simulation: nothing is written.</p></div>`;
  }

  // *The file* names its path in its head, wraps its lines and tints its keys (§4.5 screen 16)
  const tint = (text) => esc(text).split("\n").map((l) => l.replace(/^(\s*(?:- )?)([A-Za-z0-9_-]+)(:)/, '$1<span class="flk">$2</span>$3')).join("\n");

  // oxlint-disable-next-line complexity -- TD-3737
  function render() {
    drawList();
    const f = cur(), main = document.getElementById("flmain");
    if (!f) { main.innerHTML = '<p class="note">No flow to show.</p>'; return; }
    const ro = !editable(f), c = S.check || { problems: [] }, n = c.problems.length;
    const later = data.in_use ? "" : " · not yet in use";  // the cut-over's marker, read by `flow_save.listing` (TD-2467)
    const fresh = unsaved(f);
    const tag = f.place === "builtin" ? `built in${later}` : f.place === "repo" ? `${f.repo}'s · read-only` : !f.doc ? "first shape · read-only" : fresh ? "yours · not saved yet" : `yours${later}`;
    let h = '<div class="flhead">';
    h += ro || f.version ? `<span class="flname mono">${esc(f.name)}</span>` : `<input class="input flname mono" id="fname" data-fl="fname" value="${esc(f.name)}" aria-label="Flow name">`;
    h += `<span class="fltag${fresh ? " unsaved" : ""}">${esc(tag)}</span>`;
    h += S.pending ? '<span class="note">checking…</span>' : n ? `<span class="flbad">${n} problem${n > 1 ? "s" : ""}</span>` : '<span class="flok">It flows</span>';
    if (f.doc) h += `<span class="flcap">An entry comes to you after ${ro ? `<b>${esc(capOf(f))}</b>` : `<input type="number" min="2" class="input" id="maxm" data-fl="maxm" value="${esc(capOf(f))}" aria-label="Total cap">`} moves</span>`;
    h += '<span class="act">';
    if (f.doc) h += `<button type="button" class="btn sm" data-fl="copy" title="${esc(AO.help("flows-copy"))}">Copy</button>`;
    if (!ro) {
      h += `<button type="button" class="btn sm ghost" data-fl="${S.del ? "del2" : "del"}" title="${esc(AO.help("flows-delete"))}">${S.del ? "Really delete?" : "Delete"}</button>`;
      h += `<button type="button" class="btn sm primary" id="flsave" data-fl="save" title="${esc(AO.help("flows-save"))}"${n || S.pending ? " disabled" : ""}>Save</button>`;
    }
    h += "</span></div>";
    h += drawChecks(f);
    if (f.place === "repo") h += '<p class="note">A repo\'s flow changes by a pull request: The file is the text to copy into it.</p>';
    if (!f.doc) h += '<p class="note">A first-shape flow, which a team may be running. It is read here and changed in its file until the switch-over.</p>';
    const tabs = f.doc ? [["stages", "Stages"], ["walk", "Walk an entry"], ["file", "The file"]] : [["file", "The file"]];
    h += `<div class="fltabs" role="tablist">${tabs.map(([k, t]) => `<button type="button" role="tab" aria-selected="${S.tab === k}" data-fl="tab" data-k="${k}" class="${S.tab === k ? "on" : ""}">${t}</button>`).join("")}</div>`;
    h += S.tab === "file" ? `<div class="flfilehead mono">flows/${esc(f.name)}/flow.yml</div><pre class="flfile" id="flfile">${tint(c.text || f.text || "")}</pre>` : S.tab === "walk" ? drawWalk(f) : drawStages(f);
    main.innerHTML = h;
  }

  // ---- what a press does
  const uniqueFlow = (base) => { let n = base, i = 2; while (S.rows.some((r) => r.name === n)) n = `${base}-${i++}`; return n; };
  const uniqueStage = (f, base) => { const taken = [...stagesOf(f), ...auditsOf(f)].map((x) => keyOf(x.name)); let n = base, i = 2; while (taken.includes(keyOf(n))) n = `${base} ${i++}`; return n; };
  const firstModel = () => { const ms = data.models || []; return ms.includes("sonnet") ? "sonnet" : ms[0] || ""; };
  function addStage(f, kind, after) {
    if (!OUT[kind]) return;
    const s = { name: uniqueStage(f, KIND[kind][0]), does: kind, model: firstModel() }, at = Math.min(after + 1, stagesOf(f).length);
    f.doc.stages.splice(at, 0, s); S.open = at; touched();
  }
  function renames(f) {
    const out = {};
    stagesOf(f).forEach((s) => { if (s.$was && s.$was !== keyOf(s.name)) out[s.$was] = keyOf(s.name); });
    return out;
  }
  // oxlint-disable-next-line complexity -- TD-3741
  async function save(f) {
    if (S.pending || (S.check && S.check.problems.length)) return;
    // What was sent is what is recorded: the person may edit, or pick another flow, while the reply is on its way.
    const { text, info } = S.check, name = f.name, keys = stagesOf(f).map((s) => [s, keyOf(s.name)]), sent = JSON.stringify(clean(f.doc));
    try {
      const got = await post("/api/flows/save", { name, text, version: f.version || null, renames: renames(f) }, "flow_save");
      const shown = S.sel === idOf(f);
      f.version = got.version; f.text = text; f.problems = []; f.info = info;
      if (f.name !== name) { f.name = name; f.doc.name = name; if (shown) { S.sel = idOf(f); ask(); } }
      keys.forEach(([s, k]) => { s.$was = k; }); f.$saved = sent;
      if (shown) say(got.moved ? `Saved. ${got.moved} ${got.moved === 1 ? "entry" : "entries"} moved to the renamed stage.` : "");
    } catch (e) { if (S.sel === idOf(f)) say(e.message); }
    render();
  }
  async function del(f) {
    try {
      if (f.version) await post("/api/flows/save", { name: f.name, version: f.version, delete: true }, "flow_delete");
      S.rows = S.rows.filter((r) => r !== f); select(S.rows[0] || null); say("");
    } catch (e) { S.del = false; say(e.message); }
    render();
  }

  // oxlint-disable-next-line complexity -- TD-3737
  function act(el) {
    const f = cur(), d = el.dataset, si = d.si === undefined ? null : +d.si, s = si === null ? null : stagesOf(f)[si];
    const ai = d.ai === undefined ? null : +d.ai, a = ai === null ? null : auditsOf(f)[ai];
    const at = d.at ? (d.at[0] === "s" ? stagesOf(f)[+d.at.slice(1)] : auditsOf(f)[+d.at.slice(1)]) : null;
    const sub = d.sub === "1", was = S.del;
    S.del = false;
    switch (d.fl) {
      case "pick": select(S.rows.find((r) => idOf(r) === d.id)); say(""); return render();
      case "pickopt": select(S.rows.find((r) => idOf(r) === el.value)); say(""); return render();
      case "tab": S.tab = d.k; return render();
      case "brief": S.brief = S.brief === d.at ? null : d.at; return render();
      case "new": {
        const name = uniqueFlow("my-flow");
        const r = { name, place: "own", text: "", problems: [], info: [], doc: { format: 3, name, stages: [{ name: "Build", does: "build", model: firstModel(), takes: "any" }] } };
        S.rows.push(r); select(r); return render();
      }
      case "copy": {
        const name = uniqueFlow(`${f.name}-copy`), doc = clean(f.doc); doc.name = name;
        const r = { name, place: "own", text: "", problems: [], info: [], doc };
        S.rows.push(r); select(r); say("Copied. This one is yours to change, and is not saved yet."); return render();
      }
      case "del": S.del = true; return render();
      case "del2": if (was) del(f); return;
      case "save": save(f); return;
      case "fname": { const v = el.value.trim(); if (v) { f.name = v; f.doc.name = v; S.sel = idOf(f); } return touched(); }
      case "maxm": { const v = parseInt(el.value, 10); if (Number.isNaN(v)) delete f.doc["max-moves"]; else f.doc["max-moves"] = v; return touched(); }
      case "sname": {
        const v = el.value.trim(); if (!v) return render();
        const old = keyOf(s.name), now = keyOf(v);
        // A Next names a stage by its key: two stages on one key could never be told apart again, so nothing is changed.
        if (now !== old && (FIXED.includes(now) || [...stagesOf(f), ...auditsOf(f)].some((x) => x !== s && keyOf(x.name) === now))) {
          say(FIXED.includes(now) ? `${v}: a Next already means this word, so the stage keeps the name ${s.name}.` : `${v}: another stage or audit has this name, so the stage keeps the name ${s.name}.`);
          return render();
        }
        s.name = v;
        stagesOf(f).forEach((x) => outs(x).forEach((o) => { if (x[o] !== undefined) x[o] = renameIn(x[o], old, now); }));
        return touched();
      }
      case "kind":
        outs(s).forEach((o) => delete s[o]); delete s["only-when"]; s.does = el.value;
        if (s.does === "review") delete s.takes;
        return touched();
      case "model": at.model = el.value; return touched();
      case "prompts": if (el.value) at.prompts = el.value; else delete at.prompts; return touched();
      case "takes": if (el.value) s.takes = el.value; else delete s.takes; return touched();
      case "only": if (el.value) s["only-when"] = el.value; else delete s["only-when"]; return touched();
      case "dest": {
        const v = el.value, c = getSub(s, d.o, sub);
        if (v === "merge") put(s, d.o, { to: "merge" });
        else setSub(s, d.o, sub, FIXED.includes(v) ? { to: v } : { to: v, limit: c.limit });
        return touched();
      }
      case "limit": { const c = getSub(s, d.o, sub), v = parseInt(el.value, 10); setSub(s, d.o, sub, { to: c.to, limit: v >= 1 ? v : undefined }); return touched(); }
      case "ansadd": {
        const c = getSub(s, d.o, sub), answers = { ...(c.answers || {}) };
        let n = 1; while (`Answer ${n}` in answers) n++;
        answers[`Answer ${n}`] = keyOf(stagesOf(f)[0].name);
        setSub(s, d.o, sub, { to: "person", answers }); return touched();
      }
      case "anslabel": case "ansto": case "ansdel": {
        const c = getSub(s, d.o, sub), rows = Object.entries(c.answers || {}), n = +d.n;
        if (d.fl === "ansdel") rows.splice(n, 1);
        else if (d.fl === "ansto") rows[n][1] = el.value;
        else { const v = el.value.trim(); if (!v || rows.some(([l], j) => j !== n && l === v)) return render(); rows[n][0] = v; }
        setSub(s, d.o, sub, { to: "person", answers: Object.fromEntries(rows) }); return touched();
      }
      case "bpick": {
        const kind = d.at[0] === "s" ? at.does : "audit";
        if (kind !== "audit" && el.value === kind) delete at.brief; else at.brief = el.value;
        if (kind === "audit") listFor(at, el.value);
        return touched();
      }
      case "also": if (el.value) at.also = el.value; else delete at.also; return touched();
      case "palette": return addStage(f, d.k, openIdx(f));
      case "addstage": if (el.value) addStage(f, el.value, stagesOf(f).length - 1); return;
      case "delstage": f.doc.stages.splice(si, 1); return touched();
      case "up": if (si > 0) { f.doc.stages.splice(si - 1, 0, f.doc.stages.splice(si, 1)[0]); S.open = si - 1; } return touched();
      case "down": if (si < stagesOf(f).length - 1) { f.doc.stages.splice(si + 1, 0, f.doc.stages.splice(si, 1)[0]); S.open = si + 1; } return touched();
      case "addaudit": {
        if (!Array.isArray(f.doc.audits)) f.doc.audits = [];
        f.doc.audits.push({ name: uniqueStage(f, "Audit"), model: firstModel(), every: "1 days", brief: "docs" });
        return touched();
      }
      case "aname": { const v = el.value.trim(); if (v) a.name = v; return touched(); }
      case "every": case "unit": {
        const m = /^(\d+) (.+)$/.exec(String(a.every || "")) || [0, "1", "days"];
        a.every = d.fl === "every" ? `${el.value} ${m[2]}` : el.value === "never" ? "never" : `${m[1]} ${el.value}`;
        // rule 10 refuses `touching:` beside hours or days; `never` keeps it
        if (a.every !== "never" && !a.every.endsWith(" merged-pull-requests")) delete a.touching;
        return touched();
      }
      case "touching": {
        const globs = el.value.split(",").map((g) => g.trim()).filter(Boolean);
        if (globs.length) a.touching = globs; else delete a.touching;
        return touched();
      }
      case "delaudit": f.doc.audits.splice(ai, 1); if (!f.doc.audits.length) delete f.doc.audits; return touched();
      case "wstart": walkStart(f, d.k, ai); return render();
      case "wout": walkStep(f, d.o, d.skip === "1"); return render();
      case "wclock": {
        const w = S.walk;
        if (d.k === "other") { w.at = "you"; w.log.push("Other. The run stops and a question about it waits for <b>you</b> on your Queue."); }
        else { w.at = "done"; w.log.push(`${d.k === "findings" ? "Findings filed" : "Nothing found"}. The run is <b>done</b>.`); }
        return render();
      }
      case "wmerge": {
        const w = S.walk, dd = nd(stagesOf(f)[w.si][w.pend]);
        if (d.k === "ok") { w.at = "done"; w.log.push("The pull request is merged. The entry is <b>done</b>."); }
        else walkGo(f, dd.refused || { to: "person" }, "The merge is refused", `${w.si}|${w.pend}|refused`);
        return render();
      }
      case "wanswer": {
        const w = S.walk, on = w.blocked; w.at = "stage";
        w.si = on !== null && on !== undefined ? on : w.asker;
        if (on !== null && on !== undefined) { delete w.counts[w.blockedKey]; w.moves = 0; }
        w.log.push(on !== null && on !== undefined ? `You say carry on. The entry goes to <b>${esc(stagesOf(f)[w.si].name)}</b>, a fresh session reads your answer, and that move's count and the total start again.` : `You answer. The entry goes back to <b>${esc(stagesOf(f)[w.si].name)}</b>, and a fresh session reads your answer.`);
        w.blocked = null; return render();
      }
      case "wpick": {
        const w = S.walk, i = stagesOf(f).findIndex((x) => keyOf(x.name) === d.k);
        if (i >= 0) { w.si = i; w.at = "stage"; w.log.push(`You answer ${esc(d.l)}. The entry goes to <b>${esc(stagesOf(f)[i].name)}</b>, and a fresh session reads your answer.`); }
        return render();
      }
      case "wmerged": S.walk.at = "done"; S.walk.log.push("You merge the pull request by hand. Merged work ends its entry: <b>done</b>."); return render();
      default: return undefined;
    }
  }

  const FIELDS = ["SELECT", "INPUT", "TEXTAREA"];
  page.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-fl]");
    if (el && !FIELDS.includes(el.tagName)) { act(el); return; }
    const r = ev.target.closest("[data-drop]"), f = cur();
    if (r && !el && editable(f) && S.open !== +r.dataset.drop && !FIELDS.includes(ev.target.tagName)) { S.open = +r.dataset.drop; render(); }
  });
  page.addEventListener("change", (ev) => {
    const el = ev.target.closest("[data-fl]");
    if (!el || !FIELDS.includes(el.tagName)) return;
    const id = el.id; act(el);
    const again = id && document.getElementById(id); if (again) again.focus();
  });
  page.addEventListener("dragstart", (ev) => { const p = ev.target.closest && ev.target.closest("[data-pal]"); if (p) ev.dataTransfer.setData("text/plain", p.dataset.pal); });
  page.addEventListener("dragover", (ev) => { const r = ev.target.closest && ev.target.closest("[data-drop]"); if (r && editable(cur())) { ev.preventDefault(); r.classList.add("over"); } });
  page.addEventListener("dragleave", (ev) => { const r = ev.target.closest && ev.target.closest("[data-drop]"); if (r) r.classList.remove("over"); });
  page.addEventListener("drop", (ev) => {
    const r = ev.target.closest && ev.target.closest("[data-drop]"), f = cur();
    if (!r || !editable(f)) return;
    ev.preventDefault(); addStage(f, ev.dataTransfer.getData("text/plain"), +r.dataset.drop);
  });

  select(S.rows[0] || null);
  render();
})();
