// RingFence operations room: a read-only wall view of one district.
// Numbers come only from the API (nothing here is invented); the 3D map uses deck.gl from a CDN.
// Two clocks are kept apart on purpose: wall-clock time (database timestamps, UTC) and the
// response day (the simulated DEMO day counter, which the scripted demo advances in seconds).
"use strict";

const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const REFRESH_MS = 15000;
const WATCH_RETRY_MS = 120000; // field watch absent (404): look again every 2 min, not every refresh
const $ = (id) => document.getElementById(id);

// Colours from tokens.css, as RGB for deck.gl.
const C = {
  signal: [228, 87, 11], done: [44, 122, 63], partial: [210, 154, 0], watch: [62, 92, 118],
  ink: [21, 23, 26], out: [216, 209, 192], paper: [243, 240, 232],
};
const STATUS_COL = {
  pending: C.signal, assigned: C.signal, done: C.done, partial: C.partial,
  locked: C.ink, refused: C.ink, sick: C.ink,
};

async function api(path, opts = {}) {
  const { officerFetch } = await import("./session.js");
  const r = await officerFetch(path, opts);
  if (r.status === 401) throw Object.assign(new Error("signin"), { signin: true });
  if (!r.ok) {
    const msg = (await r.json().catch(() => ({})))?.error?.message;
    throw Object.assign(new Error(msg || `${path}: HTTP ${r.status}`), { status: r.status });
  }
  return r.json();
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

// ---- time ----------------------------------------------------------------------------------------

const pad = (n) => String(n).padStart(2, "0");
const ms = (iso) => (iso ? Date.parse(iso) : NaN);
function hms(iso) {
  const d = new Date(ms(iso));
  return Number.isNaN(d.getTime()) ? "–" : `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
}
function stamp(iso) { // today: HH:MM:SS, earlier: MM-DD HH:MM (all UTC)
  const d = new Date(ms(iso));
  if (Number.isNaN(d.getTime())) return "–";
  const now = new Date();
  if (d.toISOString().slice(0, 10) === now.toISOString().slice(0, 10)) return hms(iso);
  return `${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
function dur(s) {
  if (s == null || Number.isNaN(s)) return "–";
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${(s / 3600).toFixed(1)} h`;
  return `${(s / 86400).toFixed(1)} d`;
}
function since(iso) {
  if (!iso) return "–";
  const s = Math.max(0, (Date.now() - ms(iso)) / 1000);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return `${d}d ${pad(h)}h ${pad(m)}m`;
}
function tickWall() { $("o-wall").textContent = hms(new Date().toISOString()); }
tickWall();
setInterval(tickWall, 1000);

// ---- numbers ------------------------------------------------------------------------------------

const shown = new Map(); // element id -> last number shown, so refreshes count from there
function countTo(id, value, decimals = 0) {
  const node = $(id);
  if (value == null || Number.isNaN(value)) { node.textContent = "–"; return; }
  const from = shown.get(id) ?? 0;
  shown.set(id, value);
  const fmt = (v) => v.toLocaleString("en", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  if (REDUCED || from === value) { node.textContent = fmt(value); return; }
  const t0 = performance.now(), length = 1100;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / length), e = 1 - Math.pow(1 - k, 3);
    node.textContent = fmt(from + (value - from) * e);
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

let firstCaseAt = null;
function renderDashboard(d) {
  countTo("h-homes", d.households_est);
  $("h-rings").textContent = d.rings ?? "–";
  countTo("k-cov", d.coverage_pct, 1);
  $("k-cov-bar").setAttribute("aria-valuenow", d.coverage_pct ?? 0);
  $("k-cov-bar").firstElementChild.style.width = `${Math.min(100, d.coverage_pct || 0)}%`;
  countTo("k-done", d.households_done);
  countTo("k-hh", d.households_est);
  countTo("k-cases", d.cases_open);
  countTo("k-pin", d.cases_need_pin);
  $("k-pin").classList.toggle("alert", d.cases_need_pin > 0);
  countTo("k-kits", d.kits_left);
  countTo("k-teams", d.teams_active);
  countTo("k-revisit", d.revisit);
  const p = d.last_plan;
  $("k-plan").textContent = p ? `${p.status.toUpperCase()} · ${p.created_at.slice(5, 16).replace("T", " ")} UTC` : "None yet";
  $("k-plan").classList.toggle("alert", p?.status === "infeasible");
  $("o-day").textContent = d.day_index ?? "–";
  firstCaseAt = d.first_case_at;
  $("k-since").textContent = since(firstCaseAt);
  if (d.first_dispatch_at && d.first_case_at) {
    const mins = Math.max(0, (ms(d.first_dispatch_at) - ms(d.first_case_at)) / 60000);
    $("k-dispatch").textContent = `First case to first dispatch ${Math.floor(mins / 60)}h ${Math.round(mins % 60)}m`;
  } else {
    $("k-dispatch").textContent = "No team dispatched yet";
  }
}
setInterval(() => { if (firstCaseAt) $("k-since").textContent = since(firstCaseAt); }, 30000);

function renderWarnings(w) {
  const ul = $("k-warns");
  ul.replaceChildren();
  const items = w.items || [];
  if (!items.length) {
    const li = document.createElement("li");
    li.className = "info";
    li.textContent = "No warnings right now.";
    ul.append(li);
  }
  for (const it of items) {
    const li = document.createElement("li");
    if (it.level !== "warn" && it.level !== "alert") li.className = "info";
    const b = document.createElement("b"); b.textContent = it.title;
    const s = document.createElement("span"); s.textContent = it.action || it.detail || "";
    li.append(b, s);
    ul.append(li);
  }
}

function renderRings(r) {
  const tb = $("ring-rows");
  tb.replaceChildren();
  const items = (r.items || []).filter((x) => !x.deleted_at);
  if (!items.length) { tb.innerHTML = '<tr><td colspan="4" class="muted">No rings yet.</td></tr>'; return; }
  for (const x of items) {
    const tr = document.createElement("tr");
    const pct = Math.round(x.pct_done || 0);
    const cells = [
      ["id", x.label], ["state", x.state || ""], ["r", (x.households ?? 0).toLocaleString("en")],
    ];
    for (const [cls, txt] of cells) { const td = document.createElement("td"); td.className = cls; td.textContent = txt; tr.append(td); }
    const td = document.createElement("td");
    td.innerHTML = `<span class="mini" aria-hidden="true"><span style="width:${pct}%"></span></span>`;
    td.append(`${pct}%`);
    tr.append(td);
    tb.append(tr);
  }
}

// ---- response clock ----------------------------------------------------------------------------

const STEP_SHORT = {
  report_to_ring: "Ring", ring_to_plan: "Plan", plan_to_approval: "Approved",
  approval_to_dispatch: "Sent", dispatch_to_first_door: "1st door",
};

function renderClock(c) {
  $("clock-tag").textContent = c.data_label || "DEMO";
  const steps = c.steps || [];
  const med = c.medians || {};
  const withData = steps.filter((s) => med[s.key]?.n);
  const slowKey = withData.length > 1 ? withData.reduce((a, b) => (med[b.key].seconds > med[a.key].seconds ? b : a)).key : null;
  $("c-medians").innerHTML = steps.map((s) => {
    const m = med[s.key] || {};
    return `<li class="${s.key === slowKey ? "slow" : ""}" title="${esc(s.label)}: median over ${esc(m.n ?? 0)} case(s)">
      <span class="step">${esc(STEP_SHORT[s.key] || s.key)}</span>
      <span class="v num">${esc(m.n ? dur(m.seconds) : "–")}</span><span class="n">n=${esc(m.n ?? 0)}</span></li>`;
  }).join("");
  const tot = med[c.total?.key || "report_to_first_door"] || {};
  $("c-total").textContent = tot.n ? `${dur(tot.seconds)}` : "–";
  $("c-total").title = tot.n ? `median over ${tot.n} case(s) that reached a first door` : "No case has reached a first door yet";

  const cases = [...(c.cases || [])].sort((a, b) => ms(b.reported_at) - ms(a.reported_at));
  const ol = $("c-strips");
  if (!cases.length) { ol.innerHTML = '<li class="muted">No cases yet.</li>'; }
  else {
    ol.innerHTML = cases.map((x) => {
      const secs = x.seconds || {};
      const doneN = steps.filter((s) => secs[s.key] != null).length;
      const total = steps.reduce((a, s) => a + (secs[s.key] || 0), 0) + (x.waiting_seconds || 0);
      const base = Math.max(1, total * 0.03); // keeps a same-second step visible
      const segs = steps.map((s) => {
        const v = secs[s.key];
        const label = `${s.label}: `;
        if (v != null) {
          const slow = doneN > 1 && s.key === x.slowest_step;
          return `<span class="seg${slow ? " slow" : ""}" style="flex-grow:${v + base}" title="${esc(label + dur(v))}${slow ? " (slowest step)" : ""}"></span>`;
        }
        if (s.key === x.waiting_for) {
          return `<span class="seg wait" style="flex-grow:${(x.waiting_seconds || 0) + base}" title="${esc(`${label}waiting ${dur(x.waiting_seconds)} so far`)}"></span>`;
        }
        return `<span class="seg todo" style="flex:0 0 8px" title="${esc(label)}not reached"></span>`;
      }).join("");
      const d = x.days || {};
      const lastDay = [d.first_door, d.approved, d.planned, d.ring_built].find((v) => v != null);
      const days = d.reported != null ? `D${d.reported}${lastDay != null && lastDay !== d.reported ? ` → D${lastDay}` : ""}` : "day not recorded";
      let tot;
      if (x.first_door_at) tot = `${esc(dur(secs.report_to_first_door))}<small>to first door</small>`;
      else if (x.waiting_for) tot = `${esc(dur(x.waiting_seconds))}<small>waiting · ${esc(STEP_SHORT[x.waiting_for] || "")}</small>`;
      else tot = `–<small>${esc(x.status)}</small>`;
      const sub = x.death_reported ? '<small class="dead">death reported</small>' : `<small>${esc(x.ring_label || "no ring")}</small>`;
      return `<li><span class="who" title="${esc(`${x.label} reported ${stamp(x.reported_at)} UTC`)}">${esc(x.label)}${sub}</span>
        <span class="strip" role="img" aria-label="${esc(`${x.label}: ${steps.map((s) => `${STEP_SHORT[s.key]} ${secs[s.key] != null ? dur(secs[s.key]) : "not yet"}`).join(", ")}`)}">${segs}</span>
        <span class="tot">${tot}</span><span class="days">${esc(days)} · reported ${esc(stamp(x.reported_at))} UTC</span></li>`;
    }).join("");
  }
  $("c-note").textContent = `Source: /api/metrics/clock (${c.source || "database timestamps"}). ${c.note || ""}`;
}

// ---- team board ---------------------------------------------------------------------------------

function renderTeams(t) {
  $("teams-tag").textContent = t.data_label || "DEMO";
  $("t-plan").textContent = t.plan
    ? `Lists from plan ${t.plan.digest} · sent ${t.plan.dispatched_at ? `${stamp(t.plan.dispatched_at)} UTC` : "–"} · planned on response day ${t.plan.day_index}`
    : "No plan has been sent to teams yet.";
  const ol = $("t-rows");
  const teams = t.teams || [];
  if (!teams.length) { ol.innerHTML = '<li class="muted">No active teams.</li>'; }
  else {
    ol.innerHTML = teams.map((x) => {
      const n = x.doors_today || 0;
      const pd = n ? (100 * x.done_today) / n : 0, pv = n ? (100 * (x.visited_today - x.done_today)) / n : 0;
      const contact = x.last_contact_at
        ? `contact ${stamp(x.last_contact_at)} UTC · ${x.minutes_since_contact} min ago · ${x.last_contact_via}`
        : "no contact recorded";
      const kits = x.kits_reported ? `kits in bag ${x.kits_reported.qty} (STOCK ${stamp(x.kits_reported.at)})` : "kits in bag: not reported";
      const flag = x.no_contact_flag
        ? `<span class="flag">${x.minutes_since_contact != null ? `No contact ${x.minutes_since_contact} min` : "No contact since dispatch"}</span>` : "";
      return `<li class="${x.no_contact_flag ? "silent" : ""}"><span class="nm">${esc(x.name)}</span>
        <span class="cnt">${n ? `<b>${esc(x.done_today)}</b> done · <b>${esc(x.left_today)}</b> left of ${esc(n)}` : "no doors today"}</span>
        <span class="doors" role="img" aria-label="${esc(`${x.done_today} done, ${x.visited_today - x.done_today} visited not done, ${x.left_today} left`)}">
          <span class="d" style="width:${pd}%"></span><span class="v" style="width:${pv}%"></span></span>
        <span class="meta">${flag}<span>${esc(contact)}</span><span>${esc(kits)}</span></span></li>`;
    }).join("");
  }
  $("t-src").textContent = `Source: /api/timeline/teams (${t.source || ""}). ${t.note || ""}`;
}

// ---- activity feed ------------------------------------------------------------------------------

const seenFeed = new Set();
let feedPrimed = false;
function renderFeed(f) {
  $("feed-tag").textContent = f.data_label || "DEMO";
  const items = f.items || [];
  const ol = $("f-rows");
  if (!items.length) { ol.innerHTML = '<li class="muted">Nothing has happened yet.</li>'; return; }
  const frag = document.createDocumentFragment();
  for (const it of items) {
    const key = `${it.at}|${it.kind}|${it.ref}|${it.text}`;
    const li = document.createElement("li");
    li.className = `k-${String(it.kind || "").toLowerCase()}${it.level === "alert" ? " alert" : ""}${feedPrimed && !seenFeed.has(key) ? " new" : ""}`;
    const t = document.createElement("time"); t.dateTime = it.at; t.textContent = stamp(it.at); t.title = `${it.at} · ${it.source}`;
    const k = document.createElement("span"); k.className = "k"; k.textContent = it.kind;
    const x = document.createElement("span"); x.className = "t"; x.textContent = it.text;
    li.append(t, k, x);
    frag.append(li);
    seenFeed.add(key);
  }
  ol.replaceChildren(frag);
  feedPrimed = true;
  $("f-src").textContent = `Source: /api/timeline/feed (${f.source || ""}). ${f.note || ""}`;
}

// ---- field watch (agent built on another branch: the panel hides itself when the route is absent) --

let watchAbsentAt = 0;
const LEVEL_RANK = { urgent: 0, warn: 1, info: 2 };

function renderWatch(w) {
  $("watch").classList.remove("hidden");
  w = w && typeof w === "object" ? w : {};
  const mode = w.llm_mode === "live" ? "Live model" : w.llm_mode === "mock" ? "Mock rules" : (w.llm_mode || "–");
  $("w-mode").textContent = `DEMO · ${mode}`;
  const alerts = (Array.isArray(w.alerts) ? w.alerts : []).filter((a) => a && typeof a === "object")
    .sort((a, b) => (LEVEL_RANK[a.level] ?? 3) - (LEVEL_RANK[b.level] ?? 3));
  $("w-summary").textContent = w.summary || (alerts.length ? "" : w.run_id ? "No alerts in the last check." : "Not run yet. Press Check now.");
  $("w-alerts").innerHTML = alerts.map((a) => {
    const lvl = ["urgent", "warn", "info"].includes(a.level) ? a.level : "info";
    let ev = "";
    if (a.evidence != null && typeof a.evidence === "object") {
      const rows = Object.entries(a.evidence).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("");
      if (rows) ev = `<details><summary>Evidence</summary><dl>${rows}</dl></details>`;
    } else if (a.evidence != null) {
      ev = `<details><summary>Evidence</summary><dl><dt>value</dt><dd>${esc(a.evidence)}</dd></dl></details>`;
    }
    return `<li><span class="lvl ${lvl}">${esc(lvl)}</span><span class="msg">${esc(a.message || a.kind || "alert")}</span>
      ${a.suggestion ? `<span class="sugg">${esc(a.suggestion)}</span>` : ""}${ev}</li>`;
  }).join("");
  $("w-src").textContent = `Source: /api/agents/fieldwatch${w.run_id ? ` · run ${w.run_id}` : ""}${w.at ? ` · ${stamp(w.at)} UTC` : ""} · ${mode}. Numbers come from the evidence shown.`;
}

async function loadWatch(run = false) {
  if (!run && watchAbsentAt && Date.now() - watchAbsentAt < WATCH_RETRY_MS) return;
  try {
    renderWatch(run ? await post("/api/agents/fieldwatch") : await api("/api/agents/fieldwatch"));
    watchAbsentAt = 0;
  } catch (e) {
    if (e.signin) throw e;
    if (e.status === 404 || e.status === 405) { watchAbsentAt = Date.now(); $("watch").classList.add("hidden"); return; }
    $("watch").classList.remove("hidden");
    $("w-summary").textContent = `Field watch could not run: ${e.message}`;
  }
}

$("b-watch").addEventListener("click", async () => {
  const b = $("b-watch");
  b.disabled = true; b.textContent = "Checking…";
  try { await loadWatch(true); } catch (e) { if (e.signin) $("signin").classList.remove("hidden"); }
  finally { b.disabled = false; b.textContent = "Check now"; }
});

// ---- response curve (hand-drawn SVG, no chart library) -----------------------------------------

let curveData = null, curveGeo = null;
const NS = "http://www.w3.org/2000/svg";

function renderCurve(c) {
  curveData = c;
  const svg = $("curve");
  const W = svg.clientWidth || 600, H = Math.max(140, svg.clientHeight || 220), L = 30, R = 40, T = 10, B = 26;
  const days = c.days || [];
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.replaceChildren();
  const add = (tag, attrs, text) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    svg.append(n);
    return n;
  };
  curveGeo = null;
  if (!days.length) { add("text", { x: L, y: H / 2 }, "No days recorded yet."); return; }
  const maxC = Math.max(1, ...days.map((d) => d.new_cases));
  const iw = W - L - R, ih = H - T - B, bw = iw / days.length;
  const y = (v) => T + ih - (v / maxC) * ih, yp = (p) => T + ih - (p / 100) * ih;
  for (const g of [0, 0.5, 1]) add("line", { class: "grid", x1: L, x2: W - R, y1: T + ih * (1 - g), y2: T + ih * (1 - g) });
  add("text", { x: L - 6, y: T + 4, "text-anchor": "end" }, maxC);
  add("text", { x: L - 6, y: T + ih + 4, "text-anchor": "end" }, 0);
  add("text", { x: W - R + 6, y: T + 4 }, "100%");
  add("text", { x: W - R + 6, y: T + ih + 4 }, "0%");
  const every = Math.ceil(days.length / Math.max(1, Math.floor(iw / 34)));
  days.forEach((d, i) => {
    const h = T + ih - y(d.new_cases);
    const r = add("rect", { class: `bar-c${d.day === c.today ? " today" : ""}`, x: L + i * bw + bw * 0.22, y: y(d.new_cases),
      width: bw * 0.56, height: Math.max(0, h) });
    r.style.animationDelay = `${i * 60}ms`;
    r.append(Object.assign(document.createElementNS(NS, "title"), { textContent: `Day ${d.day}: ${d.new_cases} new cases, ${d.coverage_pct}% of homes protected` }));
    if (i % every === 0 || d.day === c.today) add("text", { x: L + i * bw + bw / 2, y: H - 8, "text-anchor": "middle" }, `D${d.day}`);
  });
  add("line", { class: "axis", x1: L, x2: W - R, y1: T + ih, y2: T + ih });
  const pts = days.map((d, i) => `${L + i * bw + bw / 2},${yp(d.coverage_pct || 0)}`).join(" ");
  const line = add("polyline", { class: "cov", points: pts });
  const len = Math.ceil(line.getTotalLength ? line.getTotalLength() : 2000) + 2;
  line.style.setProperty("--len", len);
  curveGeo = { L, bw, T, ih, first: days[0].day, last: days[days.length - 1].day };
  markCurve();
  const notes = ["Source: /api/metrics/curve.", c.note];
  if (c.cases_day_not_recorded) notes.push(`${c.cases_day_not_recorded} cases have no recorded day and are not shown.`);
  $("curve-note").textContent = notes.filter(Boolean).join(" ");
}

function markCurve() { // the replay day, as a dashed rule on the curve
  const svg = $("curve");
  svg.querySelectorAll(".scrub-mark, .scrub-lbl").forEach((n) => n.remove());
  if (replay == null || !curveGeo || replay < curveGeo.first || replay > curveGeo.last) return;
  const x = curveGeo.L + (replay - curveGeo.first) * curveGeo.bw + curveGeo.bw / 2;
  const l = document.createElementNS(NS, "line");
  for (const [k, v] of Object.entries({ class: "scrub-mark", x1: x, x2: x, y1: curveGeo.T, y2: curveGeo.T + curveGeo.ih })) l.setAttribute(k, v);
  const t = document.createElementNS(NS, "text");
  for (const [k, v] of Object.entries({ class: "scrub-lbl", x: x + 4, y: curveGeo.T + 10 })) t.setAttribute(k, v);
  t.textContent = `replay D${replay}`;
  svg.append(l, t);
}

// ---- response shape: Ring / Cluster / Grid --------------------------------------------------------

let strategy = null;
const SHAPE_NAME = { ring: "Rings (CATI)", cluster: "Case clusters", grid: "Grid cells" };

function renderStrategy(a) {
  strategy = a;
  $("s-lights").innerHTML = a.lights.map((l) => `<li class="${l.red ? "red" : ""}">
      <span class="lamp" aria-hidden="true"></span>
      <b>${esc(l.label)}<span class="state">${l.red ? "red" : "ok"}</span></b>
      <span class="v">${esc(Number(l.value).toLocaleString("en"))} <span class="muted">/ ${esc(Number(l.threshold).toLocaleString("en"))}</span></span>
      <span class="d">${esc(l.unit)}. ${esc(l.detail)}</span></li>`).join("");
  document.querySelectorAll(".ladder span").forEach((n) => n.classList.toggle("on", n.dataset.mode === a.mode));
  $("s-reason").textContent = a.reason;
  $("s-source").textContent = `Source: /api/strategy · ${a.red_lights} of 3 red · grid when all 3 are red (advice: ${a.source}). ${a.note}`;
  const s = a.supply || {};
  const visit = s.homes_teams_can_visit ?? 0, full = s.homes_with_full_package ?? 0;
  countTo("su-visit", visit);
  countTo("su-full", full);
  $("su-visit-bar").style.width = visit ? "100%" : "0";
  $("su-full-bar").style.width = visit ? `${Math.round((100 * full) / visit)}%` : "0";
  const rq = s.resupply_request;
  $("su-gap").innerHTML = !rq ? esc(s.note || "–")
    : (s.homes_without_kits
        ? `<b>${esc(s.homes_without_kits)} homes</b> can be reached but have no kit. `
        : "Every home the teams can reach has a kit. ")
      + `Resupply request: <b>${esc(rq.kits_short_for_day2_target)}</b> kits short for the day-2 target, ${esc(rq.kits_short_for_all_open_homes)} for all ${esc(s.open_households)} open homes (stock ${esc(s.kits_in_stock)}).`;
  $("su-note").textContent = s.note || "";
}

function renderCompare(c) {
  const shapes = ["ring", "cluster", "grid"].filter((k) => c.shapes[k]);
  const best = Math.max(...shapes.map((k) => c.shapes[k].households_by_day2));
  $("cmp-rows").innerHTML = shapes.map((k) => {
    const v = c.shapes[k];
    return `<tr class="${k === c.recommended ? "rec" : ""}"><td>${esc(SHAPE_NAME[k])}</td>
      <td class="r num">${esc(v.zones)}</td>
      <td class="r num ${v.households_by_day2 === best ? "best" : ""}">${esc(v.households_by_day2)}</td>
      <td class="r num">${esc(v.households_planned)} <span class="muted">/ ${esc(v.households_in_zones)}</span></td>
      <td class="r num">${esc(v.kits_used)}</td>
      <td>${v.checker_ok ? `<span class="ok">verified</span>` : `<span class="bad">${esc((v.checker_violations || [])[0] || "failed")}</span>`}
        <span class="muted num">${esc(v.solver_status)} · ${esc(v.seconds)} s</span></td></tr>`;
  }).join("") + `<tr><td colspan="6" class="muted">${esc(c.note)}</td></tr>`;
}

$("b-compare").addEventListener("click", async () => {
  const b = $("b-compare");
  b.disabled = true; b.textContent = "Planning…";
  try { renderCompare(await post("/api/strategy/compare", { time_limit_s: 3 })); }
  catch (e) { $("cmp-rows").innerHTML = `<tr><td colspan="6" class="bad">${esc(e.message)}</td></tr>`; }
  finally { b.disabled = false; b.textContent = "Plan all three"; }
});

$("b-cluster-plan").addEventListener("click", async () => {
  const b = $("b-cluster-plan"), msg = $("cluster-plan-msg");
  b.disabled = true; b.textContent = "Planning…"; msg.textContent = "";
  try {
    const r = await post("/api/agents/planner", { time_limit_s: 20, shape: "cluster" });
    const manual = (r.manual_options || []).map((o) => o.text || o.id).join("; ");
    msg.innerHTML = r.action === "plan_ready"
      ? `Cluster plan ready. <a href="/console.html">Approve and send it in the console</a>.`
      : r.action === "escalated"
        ? `No cluster plan meets the rules: ${esc(r.reason)}.${manual ? ` The officer's options: ${esc(manual)}.` : ""} <a href="/console.html">Details in the console</a>.`
        : esc(r.error || r.action || r.status);
  } catch (e) { msg.textContent = e.message; }
  finally { b.disabled = false; b.textContent = "Make cluster plan"; }
});

// ---- day scrubber: replay doors by response day ---------------------------------------------------

let replay = null; // null = live; a number = the end of that response day
let doorData = null, doorByTarget = new Map(), ringDay = new Map(), playTimer = null;

function renderScrubber(d) {
  doorData = d;
  doorByTarget = new Map((d.doors || []).map((x) => [x.target_id, x]));
  ringDay = new Map((d.rings || []).map((r) => [r.id, r.day_index ?? 0]));
  const max = Math.max(0, d.last_day ?? 0);
  const s = $("scrub");
  s.max = String(max);
  s.disabled = max < 1;
  $("b-play").disabled = max < 1;
  if (replay == null) s.value = String(max);
  else if (replay > max) setReplay(max);
  const every = Math.ceil((max + 1) / 15);
  $("scrub-ticks").innerHTML = Array.from({ length: max + 1 }, (_, i) =>
    `<li class="${i === d.today ? "today" : ""}">${i % every === 0 || i === max ? `D${i}` : ""}</li>`).join("");
  if (replay == null) {
    $("scrub-read").innerHTML = max < 1
      ? "Live · only response day 0 so far: nothing to replay yet"
      : `Live · drag to replay response days D0–D${max} <span class="muted">(DEMO clock)</span>`;
  } else {
    readout();
  }
}

function replayStats(day) {
  const openRings = new Set([...ringDay].filter(([, rd]) => rd <= day).map(([id]) => id));
  let doors = 0, reported = 0, done = 0, hh = 0;
  for (const x of doorData?.doors || []) {
    if (!openRings.has(x.ring_id)) continue;
    doors += 1;
    if (x.visited_day != null && x.visited_day <= day) {
      reported += 1;
      if (x.status === "done") { done += 1; hh += x.households; }
    }
  }
  return { rings: openRings.size, doors, reported, done, hh };
}

function readout() {
  if (replay == null) return;
  const s = replayStats(replay);
  const nr = doorData?.doors_day_not_recorded ? ` · ${doorData.doors_day_not_recorded} visits have no recorded day` : "";
  $("scrub-read").innerHTML = `<b>End of D${replay}</b>: ${s.rings} rings · ${s.reported} of ${s.doors} doors reported · `
    + `${s.done} done (~${s.hh} homes, EST)<br><span class="muted">Last recorded status per door${esc(nr)}</span>`;
}

function setReplay(day) {
  replay = day;
  const live = day == null;
  $("replay-flag").classList.toggle("hidden", live);
  $("replay-day").textContent = live ? "–" : day;
  $("b-live").setAttribute("aria-pressed", String(live));
  if (live) {
    $("scrub").value = $("scrub").max;
    if (doorData) renderScrubber(doorData);
  } else {
    $("scrub").value = String(day);
    readout();
  }
  visibleRingsSig = "";
  if (buildingFeats.length && window.deck) layersBase = [buildingLayer(buildingFeats, false)];
  markCurve();
}

function stopPlay() {
  clearInterval(playTimer); playTimer = null;
  $("b-play").textContent = "Play";
}

$("scrub").addEventListener("input", (e) => { stopPlay(); setReplay(Number(e.target.value)); });
$("b-live").addEventListener("click", () => { stopPlay(); setReplay(null); });
$("b-play").addEventListener("click", () => {
  if (playTimer) { stopPlay(); return; }
  const max = Number($("scrub").max);
  let d = replay == null || replay >= max ? 0 : replay;
  setReplay(d);
  $("b-play").textContent = "Pause";
  playTimer = setInterval(() => {
    d += 1;
    if (d > max) { stopPlay(); setTimeout(() => { if (!playTimer && replay === max) setReplay(null); }, 2500); return; }
    setReplay(d);
  }, REDUCED ? 2200 : 1500);
});

// ---- 3D map ------------------------------------------------------------------------------------

let deckgl = null, layersBase = [], rings = [], teams = [], orbit = !REDUCED;
let view = null, buildingFeats = [];

function ringFirstPolygon(geom) {
  if (!geom) return null;
  if (geom.type === "Polygon") return geom.coordinates;
  if (geom.type === "MultiPolygon") return geom.coordinates[0];
  return null;
}

// In replay, a door shows its last recorded status from the response day of that report; before its
// ring existed it is drawn as "outside rings".
function doorState(p) {
  if (!p.target_id) return "out";
  if (replay == null) return p.status || "pending";
  const d = doorByTarget.get(p.target_id);
  if (!d) return p.status || "pending";
  if ((ringDay.get(d.ring_id) ?? 0) > replay) return "out";
  return d.visited_day != null && d.visited_day <= replay ? d.status : "pending";
}

let buildingSig = "";
function buildingLayer(feats, first) {
  const key = `${replay}|${doorData?.doors?.length ?? 0}`;
  return new deck.PolygonLayer({
    id: "buildings", data: feats, extruded: true, wireframe: false, pickable: true,
    getPolygon: (f) => ringFirstPolygon(f.geometry),
    getElevation: (f) => (doorState(f.properties) === "out" ? 3 : 5 + Math.min(40, (f.properties.households || 1) * 3)),
    getFillColor: (f) => { const s = doorState(f.properties); return s === "out" ? C.out : STATUS_COL[s] || C.signal; },
    getLineColor: [21, 23, 26, 60],
    material: { ambient: 0.55, diffuse: 0.6, shininess: 8, specularColor: [40, 40, 40] },
    updateTriggers: { getFillColor: key, getElevation: key },
    transitions: REDUCED ? {} : {
      getFillColor: { duration: 600 },
      getElevation: first ? { duration: 1600, enter: () => [0] } : { duration: 600 },
    },
  });
}

let visibleRings = [], visibleRingsSig = "";
function liveRings() {
  const sig = `${replay}|${rings.length}|${rings.map((r) => r.id).join(",")}`;
  if (sig !== visibleRingsSig) {
    visibleRings = rings.filter((r) => !r.deleted_at && (replay == null || (ringDay.get(r.id) ?? 0) <= replay));
    visibleRingsSig = sig;
  }
  return visibleRings;
}

function overlayLayers(t) {
  const live = liveRings();
  const pulse = REDUCED ? 1 : (t % 2600) / 2600; // survey sweep: 0 -> 1 every 2.6 s
  const cells = replay == null ? strategy?.grid_cells || [] : [];
  const gridOn = strategy?.mode === "grid";
  return [
    new deck.PolygonLayer({
      id: "grid-cells", data: cells, getPolygon: (c) => c.polygon, stroked: true, filled: true,
      getFillColor: [...C.watch, gridOn ? 34 : 10], getLineColor: [...C.watch, 230], lineWidthUnits: "pixels",
      getLineWidth: gridOn ? 3 : 1.5, updateTriggers: { getFillColor: gridOn, getLineWidth: gridOn },
    }),
    new deck.TextLayer({
      id: "grid-labels", data: cells, getPosition: (c) => [c.polygon[3][0], c.polygon[3][1], 4],
      getText: (c) => `${c.label} · ${c.cases.length} case${c.cases.length === 1 ? "" : "s"}`, getSize: 12,
      getColor: C.paper, background: true, getBackgroundColor: C.watch, backgroundPadding: [4, 2],
      characterSet: "auto", getTextAnchor: "start", getAlignmentBaseline: "top", fontFamily: "IBM Plex Mono, Consolas, monospace",
    }),
    new deck.ScatterplotLayer({
      id: "ring-sweep", data: replay == null ? live : [], stroked: true, filled: false, radiusUnits: "meters",
      getPosition: (r) => [r.lon, r.lat], getRadius: (r) => r.radius_m * pulse,
      getLineColor: [...C.signal, Math.round(200 * (1 - pulse))], lineWidthUnits: "pixels", getLineWidth: 2,
      updateTriggers: { getRadius: pulse, getLineColor: pulse },
    }),
    new deck.ScatterplotLayer({
      id: "rings", data: live, stroked: true, filled: true, radiusUnits: "meters",
      getPosition: (r) => [r.lon, r.lat], getRadius: (r) => r.radius_m,
      getFillColor: [...C.signal, 14], getLineColor: (r) => (r.state === "watch" ? C.watch : C.ink),
      lineWidthUnits: "pixels", getLineWidth: 2,
    }),
    new deck.TextLayer({
      id: "ring-labels", data: live, getPosition: (r) => [r.lon, r.lat, 60], getText: (r) => r.label,
      getSize: 18, getColor: C.paper, background: true, getBackgroundColor: C.ink, backgroundPadding: [5, 2],
      fontFamily: "Barlow Condensed, Arial Narrow, sans-serif", fontWeight: 600, billboard: true,
    }),
    new deck.ScatterplotLayer({
      id: "teams", data: teams, getPosition: (m) => [m.base_lon, m.base_lat, 2], getRadius: 7, radiusUnits: "pixels",
      getFillColor: C.paper, getLineColor: C.ink, stroked: true, lineWidthUnits: "pixels", getLineWidth: 3,
    }),
    new deck.TextLayer({
      id: "team-labels", data: teams, getPosition: (m) => [m.base_lon, m.base_lat, 2], getText: (m) => m.name, characterSet: "auto",
      getSize: 13, getColor: C.ink, getPixelOffset: [0, -18], fontFamily: "IBM Plex Mono, Consolas, monospace",
    }),
  ];
}

function tooltip({ object, layer }) {
  if (!object || layer?.id !== "buildings") return null;
  const p = object.properties;
  if (!p.target_id) return { text: "Outside every ring" };
  const d = doorByTarget.get(p.target_id);
  const when = d?.visited_at ? `\nlast report ${stamp(d.visited_at)} UTC (D${d.visited_day ?? "?"})` : "";
  const shownAs = replay == null ? p.status : `${doorState(p)} at end of D${replay}`;
  return { text: `Door ${p.target_id} · ring ${p.ring} · ${shownAs}\n~${p.households} home(s), estimate${when}` };
}

// North arrow and scale bar (cartographic furniture). The scale is true at the map centre only:
// in the 3D view distances shrink toward the horizon.
let cartoSig = "";
const NICE_M = [10, 20, 25, 50, 100, 150, 200, 250, 500, 1000, 2000];
function updateCarto() {
  if (!view) return;
  const sig = `${view.bearing.toFixed(1)}|${view.zoom.toFixed(2)}|${view.latitude.toFixed(3)}`;
  if (sig === cartoSig) return;
  cartoSig = sig;
  $("north-g").setAttribute("transform", `rotate(${(-view.bearing).toFixed(1)} 17 19)`);
  const mpp = (40075016.686 * Math.abs(Math.cos((view.latitude * Math.PI) / 180))) / (512 * 2 ** view.zoom);
  const m = [...NICE_M].reverse().find((v) => v / mpp <= 120) || NICE_M[0];
  $("scale-bar").style.width = `${Math.round(m / mpp)}px`;
  $("scale-txt").textContent = m >= 1000 ? `${m / 1000} km` : `${m} m`;
}

// The camera is driven here, frame by frame: a 3.2 s tilt-in from a flat survey view, then a slow
// orbit. Any drag, zoom or rotate by the user stops both and hands the camera to them.
let intro = null; // { from, to, start } while the tilt-in runs
const ease = (k) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
const lerp = (a, b, k) => a + (b - a) * k;

function initMap(district) {
  const [s, w, n, e] = district.bbox;
  const centre = { longitude: (w + e) / 2, latitude: (s + n) / 2 };
  const target = { ...centre, zoom: 16.1, pitch: 58, bearing: -28 };
  const start = { ...centre, zoom: 14.8, pitch: 0, bearing: 0 };
  view = REDUCED ? target : start;
  if (!REDUCED) intro = { from: start, to: target, start: null };
  deckgl = new deck.Deck({
    parent: $("map3d"),
    viewState: view,
    controller: true,
    getTooltip: tooltip,
    onViewStateChange: ({ viewState, interactionState }) => {
      if (interactionState?.isDragging || interactionState?.isZooming || interactionState?.isRotating || interactionState?.isPanning) {
        intro = null;
        setOrbit(false);
      }
      view = viewState;
      deckgl.setProps({ viewState: view });
    },
    layers: [],
  });
  const frame = (t) => {
    if (intro && layersBase.length) {
      intro.start ??= t;
      const k = Math.min(1, (t - intro.start) / 3200), q = ease(k);
      view = { ...view, ...Object.fromEntries(["longitude", "latitude", "zoom", "pitch", "bearing"].map((p) => [p, lerp(intro.from[p], intro.to[p], q)])) };
      if (k >= 1) intro = null;
    } else if (!intro && orbit) {
      view = { ...view, bearing: (view.bearing + 0.04) % 360 };
    }
    deckgl.setProps({ viewState: view, layers: [...layersBase, ...overlayLayers(t)] });
    updateCarto();
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

function setOrbit(on) {
  orbit = on && !REDUCED;
  const b = $("b-orbit");
  b.textContent = orbit ? "Pause orbit" : "Orbit";
  b.setAttribute("aria-pressed", String(orbit));
}

$("b-orbit").addEventListener("click", () => setOrbit(!orbit));
$("b-flat").addEventListener("click", () => {
  if (!deckgl || !view) return;
  setOrbit(false);
  const flat = (intro ? intro.to : view).pitch < 1; // where the camera is heading, so a second click mid-turn counts
  intro = { from: { ...view }, to: { ...view, pitch: flat ? 58 : 0, bearing: flat ? -28 : 0 }, start: null };
  if (REDUCED) { view = intro.to; intro = null; }
  $("b-flat").textContent = flat ? "Top view" : "3D view";
});

function mapMessage(text) { const m = $("map-msg"); m.textContent = text; m.classList.remove("hidden"); }

// ---- load and refresh ---------------------------------------------------------------------------

// One panel failing must not blank the others: each loads on its own and shows its own error.
async function panel(path, render, errorAt) {
  try {
    const d = await api(path);
    render(d);
    return d;
  } catch (e) {
    if (e.signin) throw e;
    console.warn(path, e);
    if (errorAt) $(errorAt).textContent = `Could not load ${path}: ${e.message}`;
    return null;
  }
}

let curveSig = "";
let tick = 0, lastDoors = null; // door history (~300 KB) changes only with visits: every 4th refresh (60 s)
async function refresh(district) {
  const doorsDue = tick++ % 4 === 0 || !lastDoors;
  const [, , rr, , , , , fresh] = await Promise.all([
    panel("/api/metrics/dashboard", renderDashboard, "k-plan"),
    panel("/api/metrics/curve", (c) => { const s = JSON.stringify(c); if (s !== curveSig) { renderCurve(c); curveSig = s; } }, "curve-note"),
    panel("/api/rings", renderRings),
    panel("/api/warnings", renderWarnings),
    panel("/api/strategy", renderStrategy, "s-source"),
    panel("/api/metrics/clock", renderClock, "c-note"),
    panel("/api/timeline/teams", renderTeams, "t-src"),
    doorsDue ? panel("/api/timeline/doors", renderScrubber, "scrub-read") : Promise.resolve(null),
    panel("/api/timeline/feed?limit=80", renderFeed, "f-src"),
    loadWatch(),
  ]);
  if (rr) rings = rr.items || [];
  if (fresh) lastDoors = fresh;
  const doors = lastDoors;
  visibleRingsSig = "";
  if (window.deck && deckgl && district) {
    const fc = await api(`/api/buildings?bbox=${district.bbox.join(",")}&limit=10000`);
    // Rebuild only when a status changed, so the rise-up animation plays once, not every refresh.
    const sig = fc.features.map((f) => `${f.id}:${f.properties.status || ""}`).join("|") + `|${doors?.doors?.length ?? 0}`;
    if (sig !== buildingSig) {
      buildingFeats = fc.features.filter((f) => ringFirstPolygon(f.geometry));
      layersBase = [buildingLayer(buildingFeats, !buildingSig)];
      buildingSig = sig;
    }
  }
  $("o-updated").textContent = hms(new Date().toISOString());
}

async function main() {
  let district;
  try {
    await (await import("./session.js")).openSession(); // first, so no call fails for want of a session
    district = await api("/api/district");
  } catch (err) {
    if (err.signin) { $("signin").classList.remove("hidden"); return; }
    throw err;
  }
  $("o-district").textContent = district.name || district.id;
  try { teams = (await api("/api/teams")).items || []; } catch { teams = []; }
  if (window.deck) initMap(district);
  else mapMessage("The 3D map needs internet (it loads deck.gl). The numbers, clock, teams and log still work, and the console has the 2D map.");
  try { await refresh(district); }
  catch (e) { if (e.signin) { $("signin").classList.remove("hidden"); return; } throw e; }
  setInterval(() => refresh(district).catch((e) => {
    if (e.signin) $("signin").classList.remove("hidden");
    else console.warn("refresh failed", e);
  }), REFRESH_MS);
  let rw;
  window.addEventListener("resize", () => { clearTimeout(rw); rw = setTimeout(() => { if (curveData) renderCurve(curveData); }, 200); });
}

main().catch((e) => { console.error(e); mapMessage(`Could not load the operations room: ${e.message}`); });
