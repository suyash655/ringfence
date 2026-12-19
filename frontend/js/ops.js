// RingFence operations room: a read-only wall view of one district.
// Numbers come only from the API (nothing here is invented); the 3D map uses deck.gl from a CDN.
"use strict";

const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const REFRESH_MS = 15000;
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

async function api(path) {
  const r = await fetch(path, { credentials: "same-origin" });
  if (r.status === 401) throw Object.assign(new Error("signin"), { signin: true });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

async function post(path, body) {
  const r = await fetch(path, { method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  if (r.status === 401) throw Object.assign(new Error("signin"), { signin: true });
  if (!r.ok) throw new Error((await r.json().catch(() => ({})))?.error?.message || `${path}: HTTP ${r.status}`);
  return r.json();
}
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

// ---- numbers ------------------------------------------------------------------------------------

const shown = new Map(); // element id -> last number shown, so refreshes count from there
function countTo(id, value, decimals = 0) {
  const node = $(id);
  if (value == null || Number.isNaN(value)) { node.textContent = "–"; return; }
  const from = shown.get(id) ?? 0;
  shown.set(id, value);
  const fmt = (v) => v.toLocaleString("en", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  if (REDUCED || from === value) { node.textContent = fmt(value); return; }
  const t0 = performance.now(), dur = 1100;
  const step = (t) => {
    const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    node.textContent = fmt(from + (value - from) * e);
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function since(iso) {
  if (!iso) return "–";
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return `${d}d ${String(h).padStart(2, "0")}h ${String(m).padStart(2, "0")}m`;
}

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
    const mins = Math.max(0, (Date.parse(d.first_dispatch_at) - Date.parse(d.first_case_at)) / 60000);
    $("k-dispatch").textContent = `Case to first dispatch: ${Math.floor(mins / 60)}h ${Math.round(mins % 60)}m`;
  } else {
    $("k-dispatch").textContent = "No team dispatched yet";
  }
}
let firstCaseAt = null;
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

// ---- response curve (hand-drawn SVG, no chart library) -----------------------------------------

function renderCurve(c) {
  const svg = $("curve");
  const W = svg.clientWidth || 600, H = 220, L = 30, R = 40, T = 10, B = 26;
  const days = c.days || [];
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.replaceChildren();
  const NS = "http://www.w3.org/2000/svg";
  const add = (tag, attrs, text) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    svg.append(n);
    return n;
  };
  if (!days.length) { add("text", { x: L, y: H / 2 }, "No days recorded yet."); return; }
  const maxC = Math.max(1, ...days.map((d) => d.new_cases));
  const iw = W - L - R, ih = H - T - B, bw = iw / days.length;
  const y = (v) => T + ih - (v / maxC) * ih, yp = (p) => T + ih - (p / 100) * ih;
  for (const g of [0, 0.5, 1]) add("line", { class: "grid", x1: L, x2: W - R, y1: T + ih * (1 - g), y2: T + ih * (1 - g) });
  add("text", { x: L - 6, y: T + 4, "text-anchor": "end" }, maxC);
  add("text", { x: L - 6, y: T + ih + 4, "text-anchor": "end" }, 0);
  add("text", { x: W - R + 6, y: T + 4 }, "100%");
  add("text", { x: W - R + 6, y: T + ih + 4 }, "0%");
  days.forEach((d, i) => {
    const h = T + ih - y(d.new_cases);
    const r = add("rect", { class: `bar-c${d.day === c.today ? " today" : ""}`, x: L + i * bw + bw * 0.22, y: y(d.new_cases),
      width: bw * 0.56, height: Math.max(0, h) });
    r.style.animationDelay = `${i * 60}ms`;
    const t = add("title", {}, `Day ${d.day}: ${d.new_cases} new cases, ${d.coverage_pct}% of homes protected`);
    r.append(t);
    add("text", { x: L + i * bw + bw / 2, y: H - 8, "text-anchor": "middle" }, `D${d.day}`);
  });
  add("line", { class: "axis", x1: L, x2: W - R, y1: T + ih, y2: T + ih });
  const pts = days.map((d, i) => `${L + i * bw + bw / 2},${yp(d.coverage_pct || 0)}`).join(" ");
  const line = add("polyline", { class: "cov", points: pts });
  const len = Math.ceil(line.getTotalLength ? line.getTotalLength() : 2000) + 2;
  line.style.setProperty("--len", len);
  const notes = [c.note];
  if (c.cases_day_not_recorded) notes.push(`${c.cases_day_not_recorded} cases have no recorded day and are not shown.`);
  $("curve-note").textContent = notes.filter(Boolean).join(" ");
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
  $("s-source").textContent = `${a.red_lights} of 3 red · grid when all 3 are red (advice: ${a.source}). ${a.note}`;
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

// ---- 3D map ------------------------------------------------------------------------------------

let deckgl = null, layersBase = [], rings = [], teams = [], orbit = !REDUCED;
let view = null;

function ringFirstPolygon(geom) {
  if (!geom) return null;
  if (geom.type === "Polygon") return geom.coordinates;
  if (geom.type === "MultiPolygon") return geom.coordinates[0];
  return null;
}

let buildingSig = "";
function buildingLayer(fc, first) {
  const feats = fc.features.filter((f) => ringFirstPolygon(f.geometry));
  return new deck.PolygonLayer({
    id: "buildings", data: feats, extruded: true, wireframe: false, pickable: true,
    getPolygon: (f) => ringFirstPolygon(f.geometry),
    getElevation: (f) => (f.properties.target_id ? 5 + Math.min(40, (f.properties.households || 1) * 3) : 3),
    getFillColor: (f) => (f.properties.target_id ? STATUS_COL[f.properties.status] || C.signal : C.out),
    getLineColor: [21, 23, 26, 60],
    material: { ambient: 0.55, diffuse: 0.6, shininess: 8, specularColor: [40, 40, 40] },
    transitions: REDUCED || !first ? {} : { getElevation: { duration: 1600, enter: () => [0] } },
  });
}

function overlayLayers(t) {
  const live = rings.filter((r) => !r.deleted_at);
  const pulse = REDUCED ? 1 : (t % 2600) / 2600; // survey sweep: 0 -> 1 every 2.6 s
  const cells = strategy?.grid_cells || [];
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
      getTextAnchor: "start", getAlignmentBaseline: "top", fontFamily: "IBM Plex Mono, Consolas, monospace",
    }),
    new deck.ScatterplotLayer({
      id: "ring-sweep", data: live, stroked: true, filled: false, radiusUnits: "meters",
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
      id: "team-labels", data: teams, getPosition: (m) => [m.base_lon, m.base_lat, 2], getText: (m) => m.name,
      getSize: 13, getColor: C.ink, getPixelOffset: [0, -18], fontFamily: "IBM Plex Mono, Consolas, monospace",
    }),
  ];
}

function tooltip({ object, layer }) {
  if (!object || layer?.id !== "buildings") return null;
  const p = object.properties;
  if (!p.target_id) return { text: "Outside every ring" };
  return { text: `Ring ${p.ring} · ${p.status}\n~${p.households} home(s), estimate` };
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
  const flat = view.pitch < 1;
  intro = { from: { ...view }, to: { ...view, pitch: flat ? 58 : 0, bearing: flat ? -28 : 0 }, start: null };
  if (REDUCED) { view = intro.to; intro = null; }
  $("b-flat").textContent = flat ? "Top view" : "3D view";
});

function mapMessage(text) { const m = $("map-msg"); m.textContent = text; m.classList.remove("hidden"); }

// ---- load and refresh ---------------------------------------------------------------------------

let curveSig = "";
async function refresh(district) {
  const [dash, curve, rr, warn, strat] = await Promise.all([
    api("/api/metrics/dashboard"), api("/api/metrics/curve"), api("/api/rings"), api("/api/warnings"),
    api("/api/strategy").catch(() => null),
  ]);
  if (strat) renderStrategy(strat);
  renderDashboard(dash);
  const cs = JSON.stringify(curve);
  if (cs !== curveSig) { renderCurve(curve); curveSig = cs; } // redraw (and re-animate) only on change
  renderRings(rr);
  renderWarnings(warn);
  rings = rr.items || [];
  if (window.deck && deckgl && district) {
    const fc = await api(`/api/buildings?bbox=${district.bbox.join(",")}&limit=10000`);
    // Rebuild only when a status changed, so the rise-up animation plays once, not every refresh.
    const sig = fc.features.map((f) => `${f.id}:${f.properties.status || ""}`).join("|");
    if (sig !== buildingSig) { layersBase = [buildingLayer(fc, !buildingSig)]; buildingSig = sig; }
  }
  $("o-updated").textContent = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

async function main() {
  let district;
  try {
    district = await api("/api/district");
  } catch (err) {
    if (err.signin) { $("signin").classList.remove("hidden"); return; }
    throw err;
  }
  $("o-district").textContent = district.name || district.id;
  try { teams = (await api("/api/teams")).items || []; } catch { teams = []; }
  if (window.deck) initMap(district);
  else mapMessage("The 3D map needs internet (it loads deck.gl). The numbers below still work, and the console has the 2D map.");
  await refresh(district);
  setInterval(() => refresh(district).catch((e) => console.warn("refresh failed", e)), REFRESH_MS);
  let rw;
  window.addEventListener("resize", () => { clearTimeout(rw); rw = setTimeout(() => api("/api/metrics/curve").then(renderCurve), 200); });
}

main().catch((e) => { console.error(e); mapMessage(`Could not load the operations room: ${e.message}`); });
