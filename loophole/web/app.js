// ---- small helpers ---------------------------------------------------------
const app = document.getElementById("app"), tip = document.getElementById("tip");
const make = (ns) => (tag, props = {}, ...kids) => {
  const el = ns ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value" || k === "checked") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(Infinity).filter((x) => x != null && x !== false));   // text always goes in as text, never as HTML
  return el;
};
const h = make(false), s = make(true);
const hole = (size, i, text) => h("span", { class: `hole ${size}`, "aria-hidden": "true", style: `--i:${i ?? 0}` }, text);
const logo = (go) => h(go ? "button" : "span", { class: "logo", onclick: go, role: go ? null : "img", "aria-label": go ? "Loophole Finder, back to the start" : "Loophole Finder" }, "L", h("i"), h("i"), "phole Finder");

async function api(path, body) {
  const form = body instanceof FormData;
  const r = await fetch(`/api/${path}`, body ? { method: "POST", body: form ? body : JSON.stringify(body), headers: form ? {} : { "Content-Type": "application/json" } } : {});
  const data = await r.json().catch(() => ({ detail: "The app gave an unreadable reply. Restart it and try again." }));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `The request was not accepted: ${data.detail?.[0]?.msg ?? r.status}`);
  return data;
}
const LEVEL = { high: "Serious", medium: "Worth fixing", low: "Minor" };
const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

// ---- state -----------------------------------------------------------------
let status = { ai: false, samples: [] };
let doc = null;        // what the server said about this document
let ui = {};           // page, side taken, open finding, answers given by the reader
const SAVED = "loophole-finder";

function keep() {
  try { localStorage.setItem(SAVED, JSON.stringify({ doc, ui })); } catch { /* storage full or off: the document stays open, it just is not remembered */ }
}
function saved() {
  try { return JSON.parse(localStorage.getItem(SAVED)); } catch { return null; }
}
function open(result, more = {}) {
  doc = result;
  ui = { tab: "findings", party: doc.model?.parties[0] ?? "", marks: {}, fixes: {}, ...more };
  ui.open = groups().flatMap((g) => g[3])[0]?.key;   // one finding starts open, so the reader sees what is inside
  keep();
  show(true);
  scrollTo({ top: 0, behavior: "instant" });
}
// a document from an earlier visit is searched again, so it always matches the current version of the app
async function reopen({ doc: old, ui: was }) {
  const fresh = old.model ? await api("analyse", { clauses: old.clauses, model: old.model }) : old;
  const said = Object.fromEntries(old.findings.map((f) => [f.key, f.opinion]));
  open({ ...fresh, checks: old.checks, findings: fresh.findings.map((f) => ({ ...f, opinion: f.opinion ?? said[f.key] })) }, { party: was.party, marks: was.marks, fixes: was.fixes, facts: was.facts });
}
const clause = (id) => doc.clauses.find((c) => c.id === id);
const label = (id) => {
  const c = clause(id);
  return !c ? id : new Set(doc.clauses.map((c) => c.doc)).size > 1 ? `${c.doc}, clause ${c.label}` : `Clause ${c.label}`;
};
const title = () => doc.model?.title ?? doc.clauses[0].doc;

function busy(button, text, work) {
  const old = button.textContent;
  button.disabled = true;
  button.textContent = text;
  return work().finally(() => { button.disabled = false; button.textContent = old; });
}
const errorBox = () => h("p", { class: "error", role: "alert", hidden: true });
function fail(box, e) { box.textContent = e.message; box.hidden = false; }

// the text of a clause with the given words punched out of it
function punched(id, quotes) {
  const text = clause(id).text, out = [];
  const spans = quotes.filter(Boolean).map((q) => [text.toLowerCase().indexOf(q.toLowerCase()), q.length]).filter(([at]) => at >= 0).sort((a, b) => a[0] - b[0]);
  let pos = 0;
  for (const [at, len] of spans) {
    if (at + len <= pos) continue;
    out.push(text.slice(pos, Math.max(at, pos)), h("mark", {}, text.slice(Math.max(at, pos), at + len)));
    pos = at + len;
  }
  return [...out, text.slice(pos)];
}
const quotesOf = (f, id) => [f.quote, ...(doc.rules ?? []).filter((r) => f.rules.includes(r.id) && r.clause === id).map((r) => r.quote)];

// ---- start page --------------------------------------------------------------
async function home() {
  doc = null;
  tip.hidden = true;
  document.title = "Loophole Finder";
  const files = [], list = h("ul", { class: "files" }), err = errorBox();
  const text = h("textarea", { "aria-label": "Your rules", placeholder: "Paste the rules here" });
  const picker = h("input", { type: "file", multiple: true, accept: ".pdf,.docx,.txt,.md,.json", hidden: true, onchange: () => { add([...picker.files]); picker.value = ""; } });
  const draw = () => list.replaceChildren(...files.map((f, i) => h("li", {}, f.name, h("button", { "aria-label": `Remove ${f.name}`, onclick: () => { files.splice(i, 1); draw(); } }, "×"))));
  const add = async (more) => {
    err.hidden = true;
    for (const f of more) {
      if (!f.name.endsWith(".json")) { files.push(f); continue; }
      try {
        const old = JSON.parse(await f.text());
        return open(await api("analyse", { clauses: old.clauses, model: old.model }));
      } catch (e) { fail(err, new Error(`${f.name} is not a saved check that can be opened. ${e.message}`)); }
    }
    draw();
  };
  const go = h("button", { class: "btn main", onclick: () => busy(go, "Reading…", async () => {
    err.hidden = true;
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("text", text.value);
    try { open(await api("read", form)); } catch (e) { fail(err, e); }
  }) }, "Find the holes");
  text.addEventListener("dragover", (e) => { e.preventDefault(); text.classList.add("over"); });
  text.addEventListener("dragleave", () => text.classList.remove("over"));
  text.addEventListener("drop", (e) => { if (!e.dataTransfer.files.length) return; e.preventDefault(); text.classList.remove("over"); add([...e.dataTransfer.files]); });
  const load = (work) => async (e) => {
    const b = e.currentTarget;
    err.hidden = true;
    b.setAttribute("aria-busy", "true");
    try { await work(); } catch (x) { fail(err, x); b.removeAttribute("aria-busy"); }
  };
  const last = saved();
  app.replaceChildren(h("main", { class: "start opening" },
    logo(),
    h("h1", {}, "Find the holes in any rules."),
    h("p", { class: "lead" }, "Offer letters, policies, contracts, refund rules. See where they contradict themselves, stay silent, or cost you money over a single day or a single rupee."),
    h("div", { class: "begin" },
      h("section", { class: "sheet write" }, h("div", { class: "punches" }, hole("", 0), hole("", 2), hole("", 4)),
        text, list, picker,
        h("div", { class: "row" }, go, h("button", { class: "btn", onclick: () => picker.click() }, "Choose a file")),
        err,
        h("p", { class: "hint" }, "PDF, Word or text. Add two files to see where they disagree."),
        last?.doc && h("p", { class: "again" }, h("button", { class: "link", onclick: load(() => reopen(last)) }, `Go back to “${last.doc.model?.title ?? last.doc.clauses[0].doc}”`))),
      h("section", {}, h("h2", {}, "Or look inside one of these"),
        h("ul", { class: "slips" }, status.samples.map((x, i) => h("li", {}, h("button", { onclick: load(async () => open(await api(`sample/${x.id}`))) },
          hole("medium", 5 + i), h("span", {}, h("b", {}, x.teaser), h("small", {}, x.kind))))))))));
}

// ---- the frame around a document --------------------------------------------
const PAGES = [["findings", "The holes"], ["case", "Try my case"], ["paper", "Full document"]];
const MORE = [["check", "Is this right?"], ["logic", "Change a rule"]];

function show(opening = false) {
  tip.hidden = true;
  const at = document.activeElement?.id;
  document.title = `${title()} | Loophole Finder`;
  const parties = doc.model?.parties ?? [], real = doc.findings.filter((f) => f.proved), hurt = real.filter((f) => ui.party && f.hurts === ui.party).length;
  const turn = (id) => () => { ui.tab = id; keep(); show(); scrollTo({ top: Math.min(scrollY, app.querySelector(".tabs").offsetTop), behavior: "instant" }); };
  const page = { findings, case: yourCase, check, logic, paper }[ui.tab]();
  app.replaceChildren(h("div", { class: `desk ${opening ? "opening" : ""}` },
    h("header", { class: "side" },
      logo(home),
      h("h1", {}, title()),
      doc.model && h("p", { class: "sum" }, !real.length ? "No holes found." : `${count(real.length, "hole")} found. ${!ui.party ? "" : hurt ? `${hurt} can hurt you.` : "None of them hurt you."} Bigger holes matter more.`),
      parties.length > 1 && h("div", { class: "who", role: "group", "aria-label": "Which side are you on?" }, "I am the",
        h("div", {}, parties.map((p) => h("button", { id: `who-${p}`, "aria-pressed": String(p === ui.party), onclick: () => { ui.party = p; ui.open = null; ui.open = groups().flatMap((g) => g[3])[0]?.key; keep(); show(); } }, p)))),
      h("nav", { class: "tabs", "aria-label": "Pages" }, PAGES.filter(([id]) => doc.model || id !== "case").map(([id, name]) =>
        h("button", { id: `tab-${id}`, "aria-current": ui.tab === id && "page", onclick: turn(id) }, name))),
      h("div", { class: "also" }, doc.model && MORE.map(([id, name]) => h("button", { id: `tab-${id}`, class: "link", "aria-current": ui.tab === id && "page", onclick: turn(id) }, name)),
        doc.model && h("button", { class: "link", onclick: save }, "Save"),
        h("button", { class: "link", onclick: print_ }, "Print"))),
    h("main", { class: "sheet" }, page)));
  if (at) document.getElementById(at)?.focus({ preventScroll: true });   // the page is rebuilt on every change: keep the keyboard where it was
}

function save() {
  const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify({ clauses: doc.clauses, model: doc.model }, null, 1)], { type: "application/json" })), download: `${title()}.json` });
  a.click();
  URL.revokeObjectURL(a.href);
}
function print_() {
  const before = { ...ui };
  ui.tab = "findings"; ui.all = true;
  show();
  window.print();
  ui = before;
  show();
}

// ---- the document itself -------------------------------------------------------
function paper() {
  let name = null, i = 0;
  const go = (f) => () => { ui.tab = "findings"; ui.open = f.key; keep(); show(); document.querySelector(".finding.open")?.scrollIntoView({ block: "start" }); };
  return [h("h2", {}, title()), h("p", { class: "hint" }, "The yellow words are where the rules break. The links under each clause say how."),
    doc.clauses.map((c) => {
      const found = doc.findings.filter((f) => f.clauses.includes(c.id));
      const head = c.doc !== name && (name = c.doc) !== title() && h("h3", { class: "doc-name" }, name);
      return [head, h("div", { class: "clause", id: `c-${c.id}` },
        h("span", { class: "margin" }, found.length ? hole("", i++, c.label.length < 4 && !c.label.startsWith("¶") ? c.label : "") : c.label.startsWith("¶") ? "" : c.label),
        h("p", {}, punched(c.id, found.flatMap((f) => quotesOf(f, c.id)))),
        found.length > 0 && h("ul", {}, found.map((f) => h("li", {}, h("button", { class: "link", onclick: go(f) }, f.about ? `${f.about}: ${f.title}` : f.title)))))];
    })];
}
function readClause(id) {
  ui.tab = "paper"; keep(); show();
  document.getElementById(`c-${id}`)?.scrollIntoView({ block: "center" });
}

// ---- the holes -----------------------------------------------------------------
function groups() {
  const p = ui.party, proved = doc.findings.filter((f) => f.proved), words = doc.findings.filter((f) => !f.proved);
  const out = !doc.model ? [] : p
    ? [["against", "These can hurt you", null, proved.filter((f) => f.hurts === p)],
       ["", "Not clear, so anyone can argue", null, proved.filter((f) => !f.hurts && !f.helps)],
       ["favour", "These can help you", null, proved.filter((f) => f.helps === p && f.hurts !== p)],
       ["", "These hurt the other side", null, proved.filter((f) => (f.hurts || f.helps) && f.hurts !== p && f.helps !== p)]]
    : [["", "Where the rules break", null, proved]];
  return [...out, ["", "Words to watch", "Not proven holes, but wording that often causes trouble.", words]].filter((g) => g[3].length);
}

function findings() {
  const st = doc.stats, out = [];
  if (!doc.model) out.push(translatePanel());
  if (ui.news) out.push(h("p", { class: "note", role: "status", style: "margin-bottom:1.4rem" }, ui.news));
  if (st?.unknown || (st && !st.finished)) out.push(h("p", { class: "doubt", style: "margin-bottom:1.4rem" }, "Some of these rules were too complex to search fully, so there may be more holes than you see here."));
  const doubted = new Set(Object.values(ui.marks).filter((m) => m.no).flatMap((m) => m.rules));
  let i = 0;
  for (const [cls, name, hint, items] of groups()) out.push(h("section", { class: `group ${cls}` }, h("h2", {}, name), hint && h("p", { class: "hint" }, hint), items.map((f) => finding(f, doubted, i++))));
  if (doc.model && !doc.findings.some((f) => f.proved)) out.push(h("p", { class: "hint" }, "The search found no contradictions, gaps or sudden losses. Open “Is this right?” to check that the app read the document correctly."));
  return out;
}

function finding(f, doubted, i) {
  const isOpen = ui.all || ui.open === f.key;
  return h("article", { class: `finding ${isOpen ? "open" : ""}` },
    h("div", { class: "margin", title: LEVEL[f.severity] }, hole(f.severity, i)),
    h("button", { id: `f-${f.key}`, "aria-expanded": String(isOpen), onclick: () => { ui.open = isOpen ? null : f.key; keep(); show(); } },
      h("h3", {}, f.title), h("span", { class: "sr" }, `${LEVEL[f.severity]}. `), h("span", {}, f.about || f.clauses.map(label).join(", "))),
    isOpen && body(f, doubted));
}

function body(f, doubted) {
  const err = errorBox(), fx = ui.fixes[f.key], doubt = f.rules.some((r) => doubted.has(r));
  const same = (f.case?.facts ?? []).filter((x) => !x.changed);
  return h("div", { class: "body" },
    doubt && h("p", { class: "doubt" }, "You said the app misread this part. Correct it under “Change a rule” before relying on this."),
    ways(f),
    f.where.length > 0 && h("div", {}, h("h4", {}, "This happens when"), h("ul", { class: "when" }, f.where.map((w) => h("li", {}, w)))),
    h("div", { class: "says" }, f.clauses.map((id) => h("blockquote", {}, h("cite", {}, label(id)), punched(id, quotesOf(f, id))))),
    f.proved && h("p", {}, f.detail),
    h("div", {}, h("h4", {}, "How to fix it"), h("p", {}, f.fix),
      fx && [h("q", {}, fx.fix.new_text), h("p", {}, fx.fix.explanation),
        h("p", { class: fx.proved ? "note" : "doubt" }, fx.proved ? "Checked: this wording closes the hole and opens no serious new one." : "This wording still leaves a hole, so treat it as a starting point.")]),
    f.opinion && h("p", { class: f.opinion.verdict === "stands" ? "note" : "doubt" },
      { stands: "Claude tried to prove this wrong and could not. ", resolved_by_text: "Claude thinks the text already settles this. ", misread: "Claude thinks a clause was misread. " }[f.opinion.verdict], f.opinion.why),
    (f.chart || same.length > 0) && h("details", {}, h("summary", {}, f.chart ? "See it as a chart" : "See the full example"),
      f.chart && chart(f.chart),
      same.length > 0 && h("table", {}, h("caption", { class: "hint", style: "text-align:left;padding-top:.6rem" }, f.case.facts.length > same.length ? "The same in both cases" : "One case where it happens"),
        h("tbody", {}, same.map((x) => h("tr", {}, h("th", { scope: "row" }, x.label), h("td", {}, x.values[0])))))),
    err,
    h("div", { class: "row" },
      f.facts && h("button", { class: "btn", onclick: () => { ui.facts = { ...f.facts }; ui.tab = "case"; keep(); show(); scrollTo({ top: 0, behavior: "instant" }); } }, "Try it with my numbers"),
      f.proved && status.ai && h("button", { class: "btn", onclick: (e) => busy(e.target, "Writing and checking…", async () => {
        try { const got = await api("fix", { clauses: doc.clauses, model: doc.model, finding: f }); ui.fixes[f.key] = got; keep(); show(); } catch (x) { fail(err, x); }
      }) }, "Write better wording")));
}

// the cases side by side, with the surprising answer punched out
function ways(f) {
  const changed = f.case?.facts.filter((x) => x.changed) ?? [], ends = f.case?.results ?? [];
  if (!changed.length) return ends.length > 1 && h("div", { class: "ways" }, ends.map((r) => h("dl", {}, h("dt", {}, r.label), h("dd", { class: "end" }, r.values[0]))).map((x) => h("div", {}, x)));
  return h("div", { class: "ways" }, f.headers.map((head, i) => h("div", {}, h("h4", {}, head), h("dl", {},
    changed.map((x) => [h("dt", {}, x.label), h("dd", {}, x.values[i])]),
    ends.map((r) => [h("dt", {}, r.label), h("dd", { class: "end" }, i ? h("span", { class: "cut" }, r.values[i]) : r.values[i])])))));
}

// ---- chart: the outcome as one fact moves --------------------------------------
function ticks(lo, hi, n) {
  const raw = (hi - lo) / n || 1, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((k) => k * p).find((k) => k >= raw);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(+v.toPrecision(12));
  return out;
}
function short(v, unit) {
  const a = Math.abs(v), money = "₹$€£¥".includes(unit) && unit;
  const t = money === "₹" && a >= 1e5 ? (a >= 1e7 ? `${+(v / 1e7).toFixed(2)} cr` : `${+(v / 1e5).toFixed(2)} lakh`) : a >= 1e6 ? `${+(v / 1e6).toFixed(2)}M` : v.toLocaleString(money === "₹" ? "en-IN" : "en-US");
  return money ? unit + t : unit === "%" ? `${t}%` : t;
}
function chart(c) {
  const W = 540, H = 250, L = 66, R = 16, T = 22, B = 44, pts = c.points, ys = pts.map((p) => p.y).filter((y) => y != null);
  const x0 = pts[0].x, x1 = pts.at(-1).x, top = Math.max(...ys, 0) * 1.12 || 1, low = Math.min(...ys, 0);
  const X = (v) => L + (v - x0) / (x1 - x0 || 1) * (W - L - R), Y = (v) => H - B - (v - low) / (top - low) * (H - T - B);
  let d = "", pen = false;
  for (const p of pts) { if (p.y == null) { pen = false; continue; } d += `${pen ? "L" : "M"}${X(p.x).toFixed(1)} ${Y(p.y).toFixed(1)}`; pen = true; }
  const hair = s("line", { class: "hair", y1: T, y2: H - B, visibility: "hidden" }), dot = s("circle", { class: "dot", r: 5, visibility: "hidden" });
  const marks = c.mark.map((m) => pts.find((p) => p.x === m)).filter((p) => p?.y != null);
  const beside = (m, step) => (pts[pts.indexOf(m) + step]?.y ?? m.y) > m.y ? 19 : -9;   // keep the label off the line
  const at = (p, cx, cy) => {
    hair.setAttribute("x1", X(p.x)); hair.setAttribute("x2", X(p.x)); hair.setAttribute("visibility", "visible");
    dot.setAttribute("visibility", p.y == null ? "hidden" : "visible");
    if (p.y != null) { dot.setAttribute("cx", X(p.x)); dot.setAttribute("cy", Y(p.y)); }
    tip.replaceChildren(h("b", {}, p.ys), p.xs);
    tip.hidden = false;
    tip.style.left = `${Math.min(cx + 14, innerWidth - tip.offsetWidth - 8)}px`; tip.style.top = `${cy - tip.offsetHeight - 10}px`;
  };
  const off = () => { hair.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; };
  let focus = pts.indexOf(marks[0] ?? pts[0]);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0", "aria-label": `${c.outcome} by ${c.fact}. ${marks.map((m) => `${m.xs}: ${m.ys}`).join(". ")}. Use the arrow keys to read values.` },
    ticks(low, top, 4).map((v) => [s("line", { class: "grid", x1: L, x2: W - R, y1: Y(v), y2: Y(v) }), s("text", { x: L - 8, y: Y(v) + 4, "text-anchor": "end" }, short(v, c.yunit))]),
    ticks(x0, x1, 5).map((v) => s("text", { x: X(v), y: H - B + 18, "text-anchor": "middle" }, short(v, c.xunit))),
    s("line", { class: "axis", x1: L, x2: W - R, y1: Y(Math.max(low, 0)), y2: Y(Math.max(low, 0)) }),
    s("text", { x: (L + W - R) / 2, y: H - 8, "text-anchor": "middle" }, c.fact + ("₹$€£¥%".includes(c.xunit) ? "" : ` (${c.xunit})`)),
    s("path", { class: "curve", d }), hair,
    marks.map((m, i) => [s("circle", { class: "dot", cx: X(m.x), cy: Y(m.y), r: 5 }),
      s("text", { class: "val", x: X(m.x) + (i ? 9 : -9), y: Y(m.y) + beside(m, i ? 1 : -1), "text-anchor": i ? "start" : "end" }, m.ys)]), dot);
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect(), v = x0 + ((e.clientX - box.left) / box.width * W - L) / (W - L - R) * (x1 - x0);
    at(pts.reduce((a, b) => Math.abs(b.x - v) < Math.abs(a.x - v) ? b : a), e.clientX, e.clientY);
  });
  svg.addEventListener("pointerleave", off);
  svg.addEventListener("blur", off);
  svg.addEventListener("keydown", (e) => {
    const go = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!go) return;
    e.preventDefault();
    focus = Math.max(0, Math.min(pts.length - 1, focus + go));
    const box = svg.getBoundingClientRect(), p = pts[focus];
    at(p, box.left + X(p.x) / W * box.width, box.top + Y(p.y ?? 0) / H * box.height);
  });
  const turns = pts.filter((p, i) => i === 0 || i === pts.length - 1 || p.ys !== pts[i - 1].ys || p.ys !== pts[i + 1].ys);
  const rows = turns.length <= 14 ? turns : turns.filter((p, i) => i % Math.ceil(turns.length / 12) === 0 || c.mark.includes(p.x));
  return h("figure", { class: "chart" }, h("figcaption", {}, `${c.outcome}, with everything else kept the same`), svg,
    h("details", {}, h("summary", {}, "Show as a table"), h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, c.fact), h("th", {}, c.outcome))), h("tbody", {}, rows.map((p) => h("tr", {}, h("td", {}, p.xs), h("td", {}, p.ys)))))));
}

// ---- your own case -------------------------------------------------------------
function yourCase() {
  const m = doc.model, usual = (f) => f.type === "boolean" ? f.typical === "true" : f.type === "number" ? Number(f.typical) : f.typical;
  ui.facts = Object.fromEntries(m.facts.map((f) => [f.name, ui.facts?.[f.name] ?? usual(f)]));
  const out = h("div", { "aria-live": "polite" }), err = errorBox();
  let timer, turn = 0;
  const work = async () => {
    const mine = ++turn;
    keep();
    try {
      const r = await api("case", { model: m, facts: ui.facts, party: ui.party });
      if (mine !== turn) return;
      err.hidden = true;
      const from = (x) => [...new Set(x.rules.map((i) => label(doc.rules.find((q) => q.id === i).clause)))].join(", ");
      const line = (x) => h("div", { class: x.final ? "" : "step" }, h("dt", {}, x.label), h("dd", {}, x.status === "ok" ? x.answer : h("span", { class: "cut" }, x.answer), h("small", {}, from(x))));
      const steps = r.results.filter((x) => !x.final);
      out.replaceChildren(...[
        !r.possible && h("p", { class: "doubt" }, "These answers cannot all be true together, so the result means little."),
        h("h3", { class: "sub", style: "margin-top:0" }, "What the rules say"),
        h("dl", { class: "answers" }, r.results.filter((x) => x.final).map(line)),
        steps.length > 0 && h("details", {}, h("summary", {}, "Show the steps in between"), h("dl", { class: "answers" }, steps.map(line))),
        ui.party && h("h3", { class: "sub" }, "How to do better"),
        ui.party && r.moves.length > 0 && h("ul", { class: "moves" }, r.moves.map((v) => h("li", {}, h("b", {}, `${v.fact}: ${v.to}`), ` instead of ${v.from}.`, h("p", { class: "hint" }, `${v.outcome} goes from ${v.before} to ${v.after}.${v.unchecked ? " Nobody checks this, but saying something untrue may still be fraud." : ""}`)))),
        ui.party && !r.moves.length && !r.unsettled && h("p", { class: "hint" }, "Nothing you control gives you a better result."),
        ui.party && r.unsettled > 0 && h("p", { class: "doubt" }, "These rules were too complex to search fully, so there may be more ways."),
      ].filter(Boolean));
    } catch (e) { fail(err, e); }
  };
  const set = (name, v) => { ui.facts[name] = v; clearTimeout(timer); timer = setTimeout(work, 250); };
  work();
  const money = (f) => "₹$€£¥".includes(f.unit) && f.unit;
  return [h("h2", {}, "Try your case"), h("p", { class: "hint" }, "Change the answers on the left. The result follows the rules exactly as written."),
    h("div", { class: "two" }, h("form", { onsubmit: (e) => e.preventDefault() }, m.facts.map((f) => {
      const id = `q-${f.name}`, v = ui.facts[f.name];
      const input = f.type === "boolean" ? h("input", { id, type: "checkbox", checked: v, onchange: (e) => set(f.name, e.target.checked) })
        : f.type === "choice" ? h("select", { id, onchange: (e) => set(f.name, e.target.value) }, f.choices.map((c) => h("option", { selected: c === v }, c)))
        : h("input", { id, type: "number", min: f.min ?? 0, max: f.max, step: f.step, value: v, oninput: (e) => { if (e.target.value !== "" && e.target.checkValidity()) set(f.name, Number(e.target.value)); } });
      return h("div", { class: "field" }, h("label", { for: id }, f.label), h("div", { class: "in" }, money(f), input, f.type === "boolean" ? "Yes" : !money(f) && f.unit));
    })), h("div", {}, err, out))];
}

// ---- is this right? ----------------------------------------------------------------
function check() {
  const rules = doc.rules, quoted = rules.filter((r) => !r.issues.length).length, left = doc.coverage.filter((c) => c.state !== "used");
  const box = h("div", {}, h("p", { class: "hint", role: "status" }, "Choosing the questions that would expose a mistake…")), err = errorBox();
  const judged = doc.checks?.cases;
  const draw = (picked) => {
    const { cases, unsettled } = picked, done = cases.filter((c) => ui.marks[c.id]).length, wrong = cases.filter((c) => ui.marks[c.id]?.no).length;
    const at = Math.min(ui.q ?? 0, cases.length), c = cases[at];
    const go = (n) => { ui.q = n; keep(); draw(picked); document.getElementById("yes")?.focus({ preventScroll: true }); };
    const mark = (no) => () => { ui.marks[c.id] = { no, rules: c.rules }; go(at + 1); };
    const of = c && [...new Set(c.rules.map((r) => rules.find((x) => x.id === r).clause))];
    box.replaceChildren(...[
      judged && h("p", { style: "margin-bottom:1rem" }, `Claude answered these from the paper alone and agreed on ${judged.filter((x) => x.agrees).length} of ${judged.length}.`),
      wrong > 0 && h("p", { class: "doubt", style: "margin-bottom:1rem" }, `You said no to ${wrong}. Open “Change a rule”, correct the rule from that clause, and search again.`),
      c ? h("div", { class: "quiz" }, h("h3", {}, `Question ${at + 1} of ${cases.length}`),
          h("div", {}, "Suppose", h("ul", { class: "when" }, c.shown.map((f) => h("li", {}, `${f.label}: `, h("b", {}, f.values[0]))))),
          h("div", {}, `Then, ${c.label[0].toLowerCase()}${c.label.slice(1)}:`, h("p", { class: "then" }, c.answer ?? c.first)),
          h("div", { class: "says" }, of.map((id) => h("blockquote", {}, h("cite", {}, label(id)), punched(id, rules.filter((r) => c.rules.includes(r.id) && r.clause === id).map((r) => r.quote))))),
          c.reader && !c.agrees && h("p", { class: "doubt" }, `Claude reads it differently: ${c.reader}. “${c.quote}”`),
          h("p", {}, h("b", {}, "Is that what the paper says?")),
          h("div", { class: "row" }, h("button", { id: "yes", class: "btn main", onclick: mark(false) }, "Yes"), h("button", { class: "btn", onclick: mark(true) }, "No"),
            at > 0 && h("button", { class: "link", onclick: () => go(at - 1) }, "Back"), h("button", { class: "link", onclick: () => go(at + 1) }, "Skip")))
        : h("div", { class: "quiz" }, h("p", { class: "then" }, done === cases.length && !wrong && !unsettled ? "All correct. A small slip in reading the rules would have shown up here." : `${done} of ${cases.length} answered.`),
          h("div", { class: "row" }, h("button", { id: "yes", class: "btn", onclick: () => go(0) }, "Go through them again"))),
      unsettled > 0 && h("p", { class: "doubt" }, `${count(unsettled, "possible mistake")} could not be tested, so these questions do not cover them.`),
      doc.checks?.undecided?.length > 0 && h("p", { class: "doubt" }, `The two readings could not be fully compared for: ${doc.checks.undecided.join(", ")}.`)].filter(Boolean));
  };
  if (judged) draw(doc.checks);
  else if (ui.cases) draw(ui.cases);
  else { const mine = doc; api("cases", { clauses: doc.clauses, model: doc.model }).then((r) => { if (mine !== doc) return; ui.cases = r; keep(); draw(r); }).catch((e) => { box.replaceChildren(err); fail(err, e); }); }
  return [h("h2", {}, "Is this right?"), h("p", { class: "hint" }, "A hole is only real if the app read the paper correctly. Answer these short questions to make sure. They are picked so that a mistake would show."),
    box,
    h("ul", { class: "checks when" }, h("li", {}, `${quoted} of ${rules.length} rules quote the paper word for word.`), h("li", {}, `${doc.coverage.filter((c) => c.state !== "missed").length} of ${doc.coverage.length} clauses are used, or left out for a reason.`)),
    left.length > 0 && h("details", { class: "extra" }, h("summary", {}, "What was left out"), h("ul", { class: "when" }, left.map((c) => h("li", {}, h("button", { class: "link", onclick: () => readClause(c.clause) }, label(c.clause)), `: ${c.why || "nobody has said why"}`)))),
    second()];
}

function second() {
  const out = h("div"), err = errorBox(), reply = h("textarea", { "aria-label": "Answer from the second AI" });
  return h("details", { class: "extra" }, h("summary", {}, "Ask another AI to read it too"),
    h("p", { class: "hint" }, "A second AI reads the paper without seeing this result. The app then finds every case where the two disagree."),
    h("div", { class: "row" }, copyButton("Copy the message", () => api("prompt/second", { clauses: doc.clauses, model: doc.model, reply: "" }))),
    h("p", {}, "Paste it into a new chat, then paste the whole answer here:"), reply,
    h("button", { class: "btn main", onclick: (e) => busy(e.target, "Comparing…", async () => {
      err.hidden = true;
      try {
        const { differences: d, unsettled } = await api("import", { clauses: doc.clauses, model: doc.model, reply: reply.value });
        out.replaceChildren(...[h("p", {}, h("b", {}, d.length ? `They disagree in ${count(d.length, "place")}. Check these against the paper.` : unsettled.length ? "No difference found, but the search did not finish." : "Both readings give the same answer in every possible case.")),
          unsettled.length > 0 && h("p", { class: "doubt" }, `Could not fully compare: ${unsettled.join(", ")}.`),
          ...d.map((x) => h("div", { class: "tcase" }, x.where.length > 0 && h("ul", { class: "when" }, x.where.map((w) => h("li", {}, w))), h("p", {}, `${x.label}: this reading says `, h("b", {}, x.first), ", the other says ", h("b", {}, x.second), ".")))].filter(Boolean));
      } catch (x) { fail(err, x); }
    }) }, "Compare"), err, out);
}

function copyButton(text, get) {
  const b = h("button", { class: "btn", onclick: () => busy(b, "Preparing…", async () => {
    const { prompt } = await get();
    try { await navigator.clipboard.writeText(prompt); } catch {
      const t = h("textarea", { value: prompt, "aria-label": "Message to copy" });   // clipboard blocked: show it to copy by hand
      b.after(t); t.select(); return;
    }
    const done = h("span", { class: "hint", role: "status" }, "Copied");
    b.after(done); setTimeout(() => done.remove(), 2500);
  }).catch((e) => { const x = errorBox(); b.after(x); fail(x, e); }) }, text);
  return b;
}

// ---- change a rule ---------------------------------------------------------------
function logic() {
  return [h("h2", {}, "Change a rule"), h("p", { class: "hint" }, "These are the rules as the app understands them. Correct one, or try a new version and see which holes close."),
    doc.rules.map((r) => {
      const raw = doc.model.rules.find((x) => x.id === r.id), err = errorBox();
      const when = h("input", { value: raw.when, spellcheck: "false" }), value = h("input", { value: raw.value, spellcheck: "false" });
      const rerun = async (rules) => {
        try {
          const old = doc.findings, party = ui.party, next = await api("analyse", { clauses: doc.clauses, model: { ...doc.model, rules } });
          const keys = (l) => new Set(l.filter((f) => f.proved).map((f) => f.key)), a = keys(old), b = keys(next.findings);
          const gone = [...a].filter((k) => !b.has(k)).length, fresh = [...b].filter((k) => !a.has(k)).length;
          open(next, { party, news: `Searched again. ${count(gone, "hole")} closed, ${fresh} new.` });
        } catch (e) { fail(err, e); }
      };
      const form = h("div", { class: "edit", hidden: true }, h("label", {}, "When", when), h("label", {}, `${r.outcome} is`, value), err,
        h("div", { class: "row" },
          h("button", { class: "btn main", onclick: (e) => busy(e.target, "Searching…", () => rerun(doc.model.rules.map((x) => x.id === r.id ? { ...x, when: when.value, value: value.value } : x))) }, "Search again"),
          h("button", { class: "btn", onclick: (e) => busy(e.target, "Searching…", () => rerun(doc.model.rules.filter((x) => x.id !== r.id).map((x) => ({ ...x, overrides: x.overrides.filter((o) => o !== r.id) })))) }, "Remove this rule")));
      return h("article", { class: "rule" }, h("h3", {}, r.title),
        h("p", {}, r.when === "always" ? "Always: " : `If ${r.when}, `, `${r.outcome}: `, h("b", {}, r.says)),
        h("q", {}, r.quote),
        r.overrides.length > 0 && h("p", { class: "hint" }, `Wins over: ${r.overrides.map((o) => doc.rules.find((x) => x.id === o)?.title).join("; ")}`),
        r.issues.map((i) => h("p", { class: "bad" }, i)), r.notes.map((i) => h("p", { class: "hint" }, i)),
        h("div", { class: "row" }, h("button", { class: "link", onclick: (e) => { form.hidden = !form.hidden; e.target.textContent = form.hidden ? "Change" : "Close"; } }, "Change"),
          h("button", { class: "link", onclick: () => readClause(r.clause) }, label(r.clause))), form);
    })];
}

// ---- getting a new document read ----------------------------------------------------
function translatePanel() {
  const err = errorBox(), steps = h("ul", { class: "progress", role: "status" }), reply = h("textarea", { "aria-label": "Answer from the AI" });
  const viaClaude = h("button", { class: "btn main", onclick: () => busy(viaClaude, "Working…", async () => {
    err.hidden = true; steps.replaceChildren();
    const mine = doc;
    try {
      const r = await fetch("/api/translate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clauses: doc.clauses }) });
      if (!r.ok) throw new Error("The app refused the document. Restart it and try again.");
      const lines = r.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "", finished = false;
      for (;;) {
        const { value, done } = await lines.read();
        buf += value ?? "";
        const parts = buf.split("\n");
        buf = parts.pop();
        for (const p of parts.filter(Boolean)) {
          const ev = JSON.parse(p);
          if (ev.error) throw new Error(ev.error);
          if (ev.step) steps.append(h("li", {}, ev.step));
          if (ev.result) { finished = true; if (mine === doc) open(ev.result); }
        }
        if (done) break;
      }
      if (!finished) throw new Error("The connection dropped before the check finished. Try again.");
    } catch (e) { fail(err, e); }
  }) }, "Find the holes with Claude");
  const step = (n, name, ...rest) => h("li", {}, h("span", { class: "margin" }, hole("", n - 1, n)), h("h3", {}, name), rest);
  const paste = h("ol", { class: "steps3" },
    step(1, "Copy this message", h("p", { class: "hint" }, "It holds your whole document. To keep names or ID numbers private, go back and take them out of the text first."),
      copyButton("Copy", () => api("prompt/first", { clauses: doc.clauses, reply: "" }))),
    step(2, "Paste it into an AI chat", h("p", { class: "hint" }, h("a", { href: "https://claude.ai/new", target: "_blank", rel: "noreferrer", class: "link" }, "Open Claude"), " or use another good one. Wait for the full answer.")),
    step(3, "Paste the whole answer here", reply, h("button", { class: status.ai ? "btn" : "btn main", onclick: (e) => busy(e.target, "Searching…", async () => {
      err.hidden = true;
      try { open(await api("import", { clauses: doc.clauses, reply: reply.value })); } catch (x) { fail(err, x); }
    }) }, "Find the holes"), err));
  return h("section", { style: "margin-bottom:1.6rem" }, h("h2", { style: "font-size:1.7rem;margin-bottom:.3rem" }, "Now an AI has to read it"),
    status.ai ? [h("p", { class: "hint", style: "margin-bottom:1rem" }, "This sends the document to Anthropic and uses your API credit."), viaClaude, steps, h("details", { class: "extra", style: "margin-top:1rem" }, h("summary", {}, "Use a chat window instead"), paste)]
      : [h("p", { class: "hint", style: "margin-bottom:1.4rem" }, "Three small steps, free. The AI turns the words into exact rules, then this app searches them for holes."), paste]);
}

// ---- start ----------------------------------------------------------------------
api("status").then((r) => { status = r; }).catch(() => {}).finally(home);
