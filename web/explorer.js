// Relate Explorer — Relate itself runs here as WebAssembly (vendor/relate-wasm).
// graph.json is loaded into an in-browser RelateDb; the conflict-loop search,
// the strike/re-run and the console are all live Cypher against that database.
import init, { RelateDb } from "./vendor/relate-wasm/relate.js";

const ACCENT = "#8b1e1e";
const COLORS = { Agency: "#8b1e1e", Org: "#0a0a0a", Person: "#2b5d8a", Contract: "#b9b9b3" };
const SIZES = { Agency: 9, Org: 3.2, Person: 4.5, Contract: 1.6 };
const ROLES = "CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED";
const BATCH = 2000;

const INTERLOCK_Q = `// INTERLOCK: one person holds roles at two orgs (or their parents, SUBSIDIARY_OF{0,3})
// that the SAME agency pays. PAYS = one weighted edge per agency->recipient (sum of contracts).
MATCH (per:Person)-[r1:${ROLES}]->(ox:Org), (per)-[r2:${ROLES}]->(oy:Org)
WHERE r1 <> r2
MATCH pa = (x:Org)-[:SUBSIDIARY_OF]->{0,3}(ox), pb = (y:Org)-[:SUBSIDIARY_OF]->{0,3}(oy)
WHERE id(x) < id(y)
MATCH (x)<-[p1:PAYS]-(a:Agency)-[p2:PAYS]->(y)
// skip same corporate family: x and y must not share a parent
WHERE NOT EXISTS { MATCH (x)-[:SUBSIDIARY_OF]->{0,4}(t)<-[:SUBSIDIARY_OF]-{0,4}(y) }
WITH a, x, y, per, p1, p2, [r1, r2, p1, p2] + relationships(pa) + relationships(pb) AS facts
WHERE none(f IN facts WHERE f.id IN $struck)
RETURN a.key AS agency, x.key AS x, y.key AS y, per.key AS person,
       [{c: p1.id, amt: p1.usd, i: p1.id, w: p1.id}] AS cx,
       [{c: p2.id, amt: p2.usd, i: p2.id, w: p2.id}] AS cy, [f IN facts | f.id] AS facts`;

const REVOLVING_Q = `// REVOLVING DOOR: a person held a position at an agency AND has a role at
// (a parent of) an org that agency pays. overlap = the date ranges intersect.
MATCH (per:Person)-[h:HELD_POSITION]->(a:Agency)
MATCH (per)-[r:${ROLES}]->(o:Org)
MATCH pa = (x:Org)-[:SUBSIDIARY_OF]->{0,3}(o)
MATCH (a)-[p:PAYS]->(x)
WITH per, h, a, x, p, [h, r, p] + relationships(pa) AS facts,
     (coalesce(h.start, '0000') <= coalesce(r.end, '9999')
      AND coalesce(r.start, '0000') <= coalesce(h.end, '9999')) AS overlap
WHERE none(f IN facts WHERE f.id IN $struck)
RETURN a.key AS agency, x.key AS x, per.key AS person,
       [{c: p.id, amt: p.usd, i: p.id, w: p.id}] AS cx,
       [f IN facts | f.id] AS facts, overlap, h.title AS title`;

const $ = (id) => document.getElementById(id);
const S = { struck: new Set(), baseline: null, loops: null, selected: null, verdicts: null, lit: null, litEdges: null, sel: null, selEdges: null };
let db, graph, sigma, G, nodeByKey, relById;

const wire = (q, params) => {
  const t = performance.now();
  const r = JSON.parse(db.execute(q, params ? JSON.stringify(params) : null));
  r.wall_ms = performance.now() - t;
  return r;
};
const must = (q, params) => {
  const r = wire(q, params);
  if (r.error) throw new Error(r.error);
  return r;
};
const usd = (n) => !n ? "$0" : n >= 1e9 ? `$${(n / 1e9).toFixed(2)}B` : n >= 1e6 ? `$${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `$${(n / 1e3).toFixed(0)}K` : `$${Math.round(n)}`;
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const status = (t, ok) => { $("status").textContent = t; $("status").classList.toggle("ok", !!ok); };
const tick = () => new Promise((r) => setTimeout(r, 0));

// ---------------------------------------------------------------- load into Relate
function loadIntoRelate() {
  const t0 = performance.now();
  const byLabel = {};
  for (const n of G.nodes) (byLabel[n.label] ??= []).push({ key: n.key, props: n.props });
  for (const [label, rows] of Object.entries(byLabel)) {
    must(`CREATE INDEX IF NOT EXISTS FOR (n:${label}) ON (n.key)`);
    for (let i = 0; i < rows.length; i += BATCH)
      must(`UNWIND $rows AS r CREATE (n:${label}) SET n = r.props, n.key = r.key`, { rows: rows.slice(i, i + BATCH) });
  }
  const groups = {};
  for (const r of G.rels) {
    const k = `${r.type}|${nodeByKey[r.from].label}|${nodeByKey[r.to].label}`;
    (groups[k] ??= []).push({ from: r.from, to: r.to, id: r.id, props: r.props });
  }
  for (const [k, rows] of Object.entries(groups)) {
    const [type, a, b] = k.split("|");
    for (let i = 0; i < rows.length; i += BATCH)
      must(`UNWIND $rows AS r MATCH (a:${a} {key: r.from}), (b:${b} {key: r.to}) CREATE (a)-[x:${type}]->(b) SET x = r.props, x.id = r.id`, { rows: rows.slice(i, i + BATCH) });
  }
  return performance.now() - t0;
}

// ---------------------------------------------------------------- render
async function buildGraph() {
  const Graph = graphology.Graph ?? graphology;
  graph = new Graph({ multi: true, type: "directed" });
  const deg = {};
  for (const r of G.rels) { deg[r.from] = (deg[r.from] || 0) + 1; deg[r.to] = (deg[r.to] || 0) + 1; }
  const n = G.nodes.length;
  G.nodes.forEach((nd, i) => {
    const a = (i / n) * Math.PI * 2 * 7, rad = Math.sqrt(n) * (0.4 + (i % 97) / 97);
    graph.addNode(nd.key, {
      x: nd.x ?? Math.cos(a) * rad, y: nd.y ?? Math.sin(a) * rad, label: nd.name, base: nd.label,
      color: COLORS[nd.label] || "#888",
      size: SIZES[nd.label] + (nd.label === "Org" || nd.label === "Person" ? Math.min(5, Math.sqrt(deg[nd.key] || 0) * 0.5) : 0),
    });
  });
  for (const r of G.rels) graph.addEdgeWithKey(r.id, r.from, r.to, { color: "#d4d4cf", size: 0.6 });
  if (!G.nodes.some((x) => x.x != null)) {
    const fa2 = graphologyLibrary.layoutForceAtlas2;
    const settings = { ...fa2.inferSettings(graph), barnesHutOptimize: n > 500, slowDown: 4, gravity: 1 };
    const total = n > 5000 ? 150 : 400, step = 25;
    for (let done = 0; done < total; done += step) {
      status(`laying out ${n} nodes (ForceAtlas2) ${Math.round((done / total) * 100)}%`);
      fa2.assign(graph, { iterations: step, settings });
      await tick();
    }
  }
  sigma = new Sigma(graph, $("graph"), {
    renderEdgeLabels: false, labelFont: "ui-monospace, Menlo, monospace", labelSize: 11,
    labelRenderedSizeThreshold: 7, labelDensity: 0.5, zIndex: true, defaultEdgeColor: "#d4d4cf",
    nodeReducer: (key, d) => {
      if (!S.lit) return d;
      if (S.sel?.has(key)) return { ...d, color: ACCENT, size: d.size * 1.6, zIndex: 3, forceLabel: true };
      if (S.lit.has(key)) return { ...d, color: S.sel ? "#c98f8f" : ACCENT, size: d.size * 1.3, zIndex: 2, forceLabel: !S.sel };
      return { ...d, color: "#e9e9e5", label: "", zIndex: 0 };
    },
    edgeReducer: (key, d) => {
      if (!S.lit) return d;
      if (S.selEdges?.has(key)) return { ...d, color: ACCENT, size: 2.5, zIndex: 3 };
      if (S.litEdges.has(key)) return { ...d, color: S.sel ? "#d9b0b0" : ACCENT, size: 1.6, zIndex: 2 };
      return { ...d, color: "#f1f1ed", size: 0.3, zIndex: 0 };
    },
  });
  sigma.on("clickNode", ({ node }) => {
    const l = S.loops && [...S.loops.values()].find((x) => x.nodes.has(node));
    if (l) selectLoop(l.key);
  });
  $("graph-note").textContent = `${n} nodes · ${G.rels.length} relationships · WebGL (sigma.js)`;
}

function setLit(loops, selected) {
  if (!loops || !loops.length) { S.lit = S.litEdges = S.sel = S.selEdges = null; sigma.refresh(); return; }
  S.lit = new Set(); S.litEdges = new Set();
  for (const l of loops) { l.nodes.forEach((k) => S.lit.add(k)); l.facts.forEach((k) => S.litEdges.add(k)); }
  S.sel = selected ? selected.nodes : null; S.selEdges = selected ? selected.facts : null;
  sigma.refresh();
}

function zoomTo(nodes) {
  const pts = [...nodes].map((k) => sigma.getNodeDisplayData(k)).filter(Boolean);
  if (!pts.length) return;
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  sigma.getCamera().animate({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, ratio: Math.min(1, Math.max(0.03, Math.max(x1 - x0, y1 - y0) * 1.6)) }, { duration: 600 });
}

// ---------------------------------------------------------------- loops
const nm = (k) => nodeByKey[k]?.name ?? k;

function collect(rows, kind) {
  const m = new Map();
  for (const r of rows) {
    const key = kind === "I" ? `I|${r.agency}|${r.x}|${r.y}|${r.person}` : `R|${r.agency}|${r.person}|${r.x}`;
    let l = m.get(key);
    if (!l) {
      l = { key, kind, agency: r.agency, orgs: kind === "I" ? [r.x, r.y] : [r.x], person: r.person, facts: new Set(), contracts: new Map(), overlap: false, titles: new Set() };
      m.set(key, l);
    }
    for (const c of [...(r.cx || []), ...(r.cy || [])]) { l.contracts.set(c.c, c.amt || 0); l.facts.add(c.i); l.facts.add(c.w); }
    r.facts.forEach((f) => l.facts.add(f));
    if (r.overlap) l.overlap = true;
    if (r.title) l.titles.add(r.title);
  }
  for (const l of m.values()) {
    l.amount = [...l.contracts.values()].reduce((s, v) => s + v, 0);
    l.nodes = new Set([l.agency, l.person, ...l.orgs]);
    for (const f of l.facts) { const rel = relById[f]; if (rel) { l.nodes.add(rel.from); l.nodes.add(rel.to); } }
  }
  return m;
}

function runLoops(struck) {
  const params = { struck: [...struck] };
  const a = must(INTERLOCK_Q, params), b = must(REVOLVING_Q, params);
  const map = new Map([...collect(a.rows, "I"), ...collect(b.rows, "R")]);
  return { map, ms: a.wall_ms + b.wall_ms, engine: (a.elapsed_ms || 0) + (b.elapsed_ms || 0), rows: a.rows.length + b.rows.length };
}

async function findLoops() {
  $("find").disabled = true;
  const res = runLoops(S.struck);
  S.baseline = res.map; S.loops = res.map; S.struck = new Set();
  $("querybox").hidden = false;
  $("qtext").textContent = `// params: {"struck": []}\n\n${INTERLOCK_Q}\n\n${REVOLVING_Q}`;
  showTiming(res);
  render();
  $("find").disabled = false;
  $("find").textContent = "Re-run conflict loops";
  if (S.baseline.size) selectLoop(rank()[0].key);
}

function showTiming(res) {
  $("qms").textContent = `· ${res.ms.toFixed(0)} ms (engine ${res.engine.toFixed(0)} ms) · ${res.rows} rows`;
}

const rank = () => [...S.baseline.values()].sort((a, b) => b.amount - a.amount);

function render() {
  const live = [...S.loops.values()];
  const people = new Set(live.map((l) => l.person));
  const total = live.reduce((s, l) => s + l.amount, 0);
  const il = live.filter((l) => l.kind === "I").length, rd = live.filter((l) => l.kind === "R").length;
  $("summary").innerHTML = `<b>${live.length}</b> loops (${il} interlock · ${rd} revolving-door) · <b>${people.size}</b> people · ${usd(total)} agency→company payments touched (summed per loop, overlaps counted)` +
    (S.struck.size ? ` — ${live.length} of ${S.baseline.size} survive` : "");
  const sb = $("struckbar");
  sb.hidden = !S.struck.size;
  sb.innerHTML = `${S.struck.size} fact(s) struck · ${S.baseline.size - live.length} loop(s) broken · <a href="#" id="restore">restore all</a>`;
  if (S.struck.size) $("restore").onclick = (e) => { e.preventDefault(); S.struck.clear(); rerun(); };
  $("loops").innerHTML = rank().map((l, i) => {
    const alive = S.loops.has(l.key), v = S.verdicts?.[l.key];
    const flags = (l.kind === "I" ? `<span class="tag">interlock</span>` : `<span class="tag">revolving</span>`) + (l.overlap ? `<span class="tag red">dates overlap</span>` : "") +
      (v ? `<span class="tag red">${esc(v.verdict)} ${v.conflict ?? ""}–${v.clear ?? ""}</span>` : "");
    const what = l.kind === "I" ? `${esc(nm(l.orgs[0]))} ⇄ ${esc(nm(l.orgs[1]))}` : esc(nm(l.orgs[0]));
    return `<li data-k="${esc(l.key)}" class="${alive ? "" : "broken"} ${S.selected === l.key ? "sel" : ""}">
      <span class="rk mono">${String(i + 1).padStart(2, "0")}</span><span><b>${what}</b></span><span class="usd mono">${usd(l.amount)}</span>
      <span class="sub mono">${flags} ${esc(nm(l.person))} · ${esc(nm(l.agency))}</span></li>`;
  }).join("");
  for (const li of $("loops").children) li.onclick = () => selectLoop(li.dataset.k);
  setLit(live, S.loops.get(S.selected));
}

function factText(id) {
  const r = relById[id];
  if (!r) return id;
  const dates = r.props.start || r.props.end ? ` (${r.props.start ?? "…"} – ${r.props.end ?? "present"})` : "";
  const title = r.props.title ? ` “${r.props.title}”` : "";
  const amt = r.type === "AWARDED_TO" ? ` ${usd(nodeByKey[r.from].props.amount)}` : "";
  return `${esc(nm(r.from))} <span class="mono">—${r.type}→</span> ${esc(nm(r.to))}${title}${dates}${amt}`;
}

function selectLoop(key) {
  S.selected = key;
  const base = S.baseline.get(key), cur = S.loops.get(key);
  if (!base) return;
  const v = S.verdicts?.[key];
  const facts = [...base.facts].filter((f) => relById[f]).sort((a, b) => relById[a].type.localeCompare(relById[b].type));
  const hasPerson = base.kind === "I"
    ? `${esc(nm(base.agency))} pays <b>${esc(nm(base.orgs[0]))}</b> and <b>${esc(nm(base.orgs[1]))}</b>; <b>${esc(nm(base.person))}</b> holds roles at both (≤3 subsidiary hops).`
    : `<b>${esc(nm(base.person))}</b> ${base.titles.size ? `(${esc([...base.titles].join(", "))}) ` : ""}held a position at ${esc(nm(base.agency))}, which pays <b>${esc(nm(base.orgs[0]))}</b>, where they have a role${base.overlap ? " — <b>dates overlap</b>" : ""}.`;
  $("detail").hidden = false;
  $("detail").innerHTML = `<h3>${cur ? "Loop" : "Loop — BROKEN by struck facts"} · ${usd(base.amount)}</h3>
    <p>${hasPerson}</p>
    ${v ? `<p class="mono"><span class="tag red">jury ${esc(v.verdict)}</span> ${v.conflict}–${v.clear} · p=${v.p}</p>` : ""}
    <p class="mono" style="margin:8px 0 2px">FACTS (${facts.length}) — strike one to re-run the Cypher</p>
    ${facts.map((f) => `<div class="fact ${S.struck.has(f) ? "struck" : ""}"><span class="ft">${factText(f)}<br><span class="fid mono">${esc(f)}</span></span>
      <button class="small ${S.struck.has(f) ? "ghost" : ""}" data-f="${esc(f)}">${S.struck.has(f) ? "Restore" : "Strike"}</button></div>`).join("")}`;
  for (const b of $("detail").querySelectorAll("button[data-f]")) b.onclick = () => strike(b.dataset.f);
  for (const li of $("loops").children) li.classList.toggle("sel", li.dataset.k === key);
  setLit([...S.loops.values()], cur);
  zoomTo(base.nodes);
}

function strike(id) {
  S.struck.has(id) ? S.struck.delete(id) : S.struck.add(id);
  rerun();
}

function rerun() {
  const res = runLoops(S.struck);
  S.loops = res.map;
  showTiming(res);
  $("qtext").textContent = `// params: {"struck": ${JSON.stringify([...S.struck])}}\n\n${INTERLOCK_Q}\n\n${REVOLVING_Q}`;
  render();
  if (S.selected) selectLoop(S.selected);
}

// ---------------------------------------------------------------- console
function runConsole() {
  const q = $("cypher").value.trim();
  if (!q) return;
  const t = performance.now();
  let out;
  try {
    if (/;\s*\S/.test(q)) {
      const rs = JSON.parse(db.executeScript(q));
      out = Array.isArray(rs) ? rs[rs.length - 1] : rs;
    } else out = JSON.parse(db.execute(q, null));
  } catch (e) { out = { error: String(e) }; }
  const ms = performance.now() - t;
  $("cms").textContent = `${ms.toFixed(1)} ms`;
  if (!out || out.error) { $("cresult").innerHTML = `<div class="err">${esc(out?.error ?? "no result")}</div>`; return; }
  const cols = out.columns || [], rows = out.rows || [];
  const cell = (v) => esc(v !== null && typeof v === "object" ? JSON.stringify(v) : v ?? "null");
  $("cresult").innerHTML = `<table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${
    rows.slice(0, 500).map((r) => `<tr>${cols.map((c) => `<td title="${cell(r[c])}">${cell(r[c])}</td>`).join("")}</tr>`).join("")}</tbody></table>` +
    `<div class="mono" style="padding:4px 8px;color:#6b6b66">${rows.length} row(s)${rows.length > 500 ? " (first 500 shown)" : ""}</div>`;
}

// ---------------------------------------------------------------- boot
async function main() {
  $("legend").innerHTML = Object.entries(COLORS).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("");
  $("run").onclick = runConsole;
  $("cypher").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) runConsole(); });
  $("find").onclick = () => findLoops().catch(fail);
  const gres = await fetch("data/graph.json");
  if (!gres.ok) throw new Error("data/graph.json missing — run: python tools/export_wasm.py");
  G = await gres.json();
  if (G.has_verdicts) S.verdicts = await fetch("data/verdicts.json").then((r) => r.json()).catch(() => null);
  nodeByKey = Object.fromEntries(G.nodes.map((n) => [n.key, n]));
  relById = Object.fromEntries(G.rels.map((r) => [r.id, r]));
  status("initialising Relate WebAssembly…");
  await init();
  db = new RelateDb();
  const ms = loadIntoRelate();
  status(`loaded ${G.nodes.length} nodes / ${G.rels.length} relationships into Relate (WASM) in ${Math.round(ms)} ms`, true);
  const loadMsg = $("status").textContent;
  await buildGraph();
  status(loadMsg, true);
  $("find").disabled = false;
  window.__explorer = { db, S, runLoops: () => runLoops(S.struck), ready: true, loadMs: ms };
  if (new URLSearchParams(location.search).has("auto")) await findLoops();
}
const fail = (e) => { console.error(e); status(`error: ${e.message || e}`); };
main().catch(fail);
