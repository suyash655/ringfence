// RingFence survey map: plain SVG, no tile server. SVG units are METRES from the district
// centre (equirectangular projection, fine at district scale), so rings and the scale bar are exact.
// Used by the landing page (public footprints) and the console (statuses, rings, pins).

const NS = "http://www.w3.org/2000/svg";
const M_PER_DEG_LAT = 110540;
// Optional satellite photo layer: Esri World Imagery tiles, no key. Needs internet; the plain map
// never does. Photo dates vary by place and are NOT from any outbreak shown on top.
const SAT_URL = (z, x, y) => `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}`;
export const SAT_CREDIT = "Satellite: Esri World Imagery (Esri, Maxar, Earthstar Geographics) · photo date varies, not from the outbreak";

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function el(tag, attrs = {}, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}

export class SurveyMap {
  constructor(container, bbox, opts = {}) {
    const [s, w, n, e] = bbox;
    this.lat0 = (s + n) / 2;
    this.lon0 = (w + e) / 2;
    this.kx = Math.cos((this.lat0 * Math.PI) / 180) * 111320;
    this.opts = opts;
    const [x1, y1] = this.project(w, n);
    const [x2, y2] = this.project(e, s);
    this.full = { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
    this.view = { ...this.full };
    this.svg = el("svg", { class: "survey-map", role: "img", "aria-label": opts.label || "Map of building footprints" }, container);
    this.svg.style.width = "100%";
    this.svg.style.height = "100%";
    this.gTiles = el("g", { class: "lyr-tiles" }, this.svg);
    this._tiles = new Map(); // "z/x/y" -> <image>, kept while panning
    this.basemap = "plain";
    this.gBuild = el("g", { class: "lyr-buildings" }, this.svg);
    this.gRings = el("g", { class: "lyr-rings" }, this.svg);
    this.gPins = el("g", { class: "lyr-pins" }, this.svg);
    // Motion bookkeeping: when each ring / pin first appeared and when a ring last changed state.
    // Overlays are redrawn on every zoom and console refresh, so animations are resumed with a
    // negative delay (their age) instead of restarting.
    this._born = new Map();
    this._ringState = new Map();
    this._changed = new Map();
    this._bldCls = null;
    this.applyView();
    if (window.ResizeObserver) new ResizeObserver(() => this.applyView()).observe(this.svg);
    if (opts.interactive !== false) this.enablePanZoom();
  }

  project(lon, lat) {
    return [(lon - this.lon0) * this.kx, -(lat - this.lat0) * M_PER_DEG_LAT];
  }

  unproject(x, y) {
    return [this.lon0 + x / this.kx, this.lat0 - y / M_PER_DEG_LAT];
  }

  applyView() {
    const v = this.view;
    this.svg.setAttribute("viewBox", `${v.x} ${v.y} ${v.w} ${v.h}`);
    const k = this.metresPerPixel();
    if (k !== this._k) {
      this._k = k;
      this.drawOverlays();
    }
    if (this.basemap === "satellite") this.drawTiles();
    if (this.onview) this.onview(k);
  }

  // "plain" (footprints only, works offline) or "satellite" (photo underneath, needs internet)
  setBasemap(kind) {
    this.basemap = kind === "satellite" ? "satellite" : "plain";
    this.svg.classList.toggle("sat", this.basemap === "satellite");
    if (this.basemap === "satellite") this.drawTiles();
    else this.gTiles.replaceChildren();
  }

  // Web-Mercator tiles placed on this map's metre grid by their corners. Inside one tile the two
  // projections differ by well under a metre at street zoom, so footprints sit on their roofs.
  drawTiles() {
    const r = this.svg.getBoundingClientRect();
    if (!r.width) return;
    const v = this.view;
    const s = Math.max(v.w / r.width, v.h / r.height);
    const vis = { x: v.x - (r.width * s - v.w) / 2, y: v.y - (r.height * s - v.h) / 2, w: r.width * s, h: r.height * s };
    const [w, n] = this.unproject(vis.x, vis.y);
    const [e, so] = this.unproject(vis.x + vis.w, vis.y + vis.h);
    const cos = Math.cos((this.lat0 * Math.PI) / 180);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    // zoom 17 at most: Esri has no finer photos for many towns (it serves a "Map data not yet available" tile)
    let z = Math.min(17, Math.max(3, Math.ceil(Math.log2((156543.03 * cos) / (s / dpr)))));
    const tx = (lon, zz) => Math.floor(((lon + 180) / 360) * 2 ** zz);
    const ty = (lat, zz) => { const t = Math.tan((lat * Math.PI) / 180); return Math.floor(((1 - Math.log(t + 1 / Math.cos((lat * Math.PI) / 180)) / Math.PI) / 2) * 2 ** zz); };
    while (z > 3 && (tx(e, z) - tx(w, z) + 1) * (ty(so, z) - ty(n, z) + 1) > 64) z--;
    const lonOf = (x) => (x / 2 ** z) * 360 - 180;
    const latOf = (y) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / 2 ** z))) * 180) / Math.PI;
    const keep = [];
    const ov = s * 0.6; // overlap tiles by ~half a screen pixel: no hairline seams between photos
    for (let x = tx(w, z); x <= tx(e, z); x++) {
      for (let y = ty(n, z); y <= ty(so, z); y++) {
        const key = `${z}/${x}/${y}`;
        let img = this._tiles.get(key);
        if (!img) {
          const [x1, y1] = this.project(lonOf(x), latOf(y));
          const [x2, y2] = this.project(lonOf(x + 1), latOf(y + 1));
          img = el("image", { href: SAT_URL(z, x, y), x: x1, y: y1, width: x2 - x1 + ov, height: y2 - y1 + ov, preserveAspectRatio: "none" });
          img.addEventListener("error", () => img.remove(), { once: true });
          this._tiles.set(key, img);
          if (this._tiles.size > 400) this._tiles.delete(this._tiles.keys().next().value);
        }
        keep.push(img);
      }
    }
    this.gTiles.replaceChildren(...keep);
  }

  metresPerPixel() {
    const r = this.svg.getBoundingClientRect();
    return r.width ? Math.max(this.view.w / r.width, this.view.h / r.height) : 1;
  }

  zoom(f, cx, cy) {
    const v = this.view;
    const nw = Math.min(this.full.w * 1.5, Math.max(80, v.w * f));
    const k = nw / v.w;
    cx ??= v.x + v.w / 2;
    cy ??= v.y + v.h / 2;
    this.view = { x: cx - (cx - v.x) * k, y: cy - (cy - v.y) * k, w: v.w * k, h: v.h * k };
    this.applyView();
  }

  fitTo(x, y, radius) {
    const pad = radius * 2.6;
    const ar = this.full.w / this.full.h;
    const h = pad, w = pad * ar;
    this.view = { x: x - w / 2, y: y - h / 2, w, h };
    this.applyView();
  }

  reset() {
    this.view = { ...this.full };
    this.applyView();
  }

  svgPoint(evt) {
    const r = this.svg.getBoundingClientRect();
    const v = this.view;
    const s = Math.max(v.w / r.width, v.h / r.height);
    const ox = (r.width * s - v.w) / 2, oy = (r.height * s - v.h) / 2; // preserveAspectRatio: xMidYMid meet
    return [v.x - ox + (evt.clientX - r.left) * s, v.y - oy + (evt.clientY - r.top) * s];
  }

  enablePanZoom() {
    let drag = null;
    this.svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const [x, y] = this.svgPoint(e);
      this.zoom(e.deltaY > 0 ? 1.2 : 1 / 1.2, x, y);
    }, { passive: false });
    this.svg.addEventListener("pointerdown", (e) => {
      drag = { x: e.clientX, y: e.clientY, v: { ...this.view }, moved: false };
      this.svg.setPointerCapture(e.pointerId);
    });
    this.svg.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const s = this.metresPerPixel();
      const dx = (e.clientX - drag.x) * s, dy = (e.clientY - drag.y) * s;
      if (Math.abs(dx) + Math.abs(dy) > 3 * s) drag.moved = true;
      this.view = { ...drag.v, x: drag.v.x - dx, y: drag.v.y - dy };
      this.applyView();
    });
    this.svg.addEventListener("pointerup", (e) => {
      const wasClick = drag && !drag.moved;
      drag = null;
      if (wasClick && this.onclick) {
        const [x, y] = this.svgPoint(e);
        const [lon, lat] = this.unproject(x, y);
        this.onclick({ lat, lon, x, y });
      }
    });
  }

  // buildings: [{coords: [[lon,lat],...], cls: "st-done"}]; grouped into one <path> per class (fast)
  setBuildings(list) {
    this.gBuild.replaceChildren();
    const byCls = new Map();
    const first = this._bldCls === null;
    const prev = this._bldCls || new Map();
    const now = new Map();
    let changed = "";
    for (const b of list) {
      let d = "";
      b.coords.forEach(([lon, lat], i) => {
        const [x, y] = this.project(lon, lat);
        d += (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
      });
      d += "Z";
      byCls.set(b.cls, (byCls.get(b.cls) || "") + d);
      const key = d.slice(0, 40);
      now.set(key, b.cls);
      if (!first && prev.has(key) && prev.get(key) !== b.cls) changed += d;
    }
    this._bldCls = now;
    for (const cls of ["b-out", "st-pending", "st-assigned", "st-partial", "st-done", "st-locked", "st-refused", "st-sick"]) {
      if (byCls.has(cls)) el("path", { d: byCls.get(cls), class: "bld " + cls }, this.gBuild);
    }
    this.gBuild.classList.toggle("first", first);
    // buildings whose status just changed (e.g. a team reported them DONE) glow once
    if (changed) el("path", { d: changed, class: "bld-flash" }, this.gBuild);
  }

  // rings: [{lat, lon, radius_m, label, state, sub}] and pins: [{lat, lon, label, kind}].
  // Labels and pins keep a constant SCREEN size, so they are redrawn when the zoom changes.
  setRings(rings) {
    this.rings = rings;
    this.drawOverlays();
  }

  setPins(pins) {
    this.pins = pins;
    this.drawOverlays();
  }

  drawOverlays() {
    if (!this.gRings) return;
    const k = this._k || this.metresPerPixel() || 1;
    const now = performance.now();
    const FRESH_MS = 1900;
    this.gRings.replaceChildren();
    this.svg.style.setProperty("--phase", `${-now.toFixed(0)}ms`); // one shared clock keeps ripples in step across redraws
    for (const r of this.rings || []) {
      const [x, y] = this.project(r.lon, r.lat);
      const key = r.key || `${r.lat.toFixed(6)},${r.lon.toFixed(6)}`;
      if (!this._born.has(key)) this._born.set(key, now);
      const was = this._ringState.get(key);
      if (was && was !== r.state) this._changed.set(key, now);
      this._ringState.set(key, r.state);
      const age = now - this._born.get(key);
      const cage = now - (this._changed.get(key) ?? -1e9);
      const g = el("g", { class: "ring ring-" + r.state }, this.gRings);
      if (age < FRESH_MS) { g.classList.add("fresh"); g.style.setProperty("--age", `${-age.toFixed(0)}ms`); }
      if (cage < FRESH_MS) { g.classList.add("changed"); g.style.setProperty("--cage", `${-cage.toFixed(0)}ms`); }
      el("circle", { cx: x, cy: y, r: r.radius_m, class: "ring-ripple" }, g);
      if (age < FRESH_MS) el("circle", { cx: x, cy: y, r: r.radius_m, class: "ring-draw", pathLength: 100, "stroke-width": 3.2 * k, transform: `rotate(-90 ${x} ${y})` }, g);
      el("circle", { cx: x, cy: y, r: r.radius_m, class: "ring-line" }, g);
      el("circle", { cx: x, cy: y, r: 4.5 * k, class: "ring-centre" }, g);
      const a = Math.PI / 4;
      const lx = x + r.radius_m * Math.cos(a), ly = y - r.radius_m * Math.sin(a);
      el("line", { x1: x, y1: y, x2: lx, y2: ly, class: "ring-leader" }, g);
      const t = el("text", { x: lx + 6 * k, y: ly - 4 * k, class: "ring-label", style: `font-size:${15 * k}px;stroke-width:${3 * k}px` }, g);
      t.textContent = r.label;
      if (r.title) el("title", {}, g).textContent = r.title;
      // details only when the ring is big on screen or there are few rings, so labels never pile up
      const roomy = r.radius_m / k >= 120 || (this.rings || []).length <= 4;
      if (r.sub && roomy) {
        const t2 = el("text", { x: lx + 6 * k, y: ly + 12 * k, class: "ring-sub", style: `font-size:${11 * k}px;stroke-width:${3 * k}px` }, g);
        t2.textContent = r.sub;
      }
    }
    this.gPins.replaceChildren();
    for (const p of this.pins || []) {
      const [x, y] = this.project(p.lon, p.lat);
      const g = el("g", { class: "pin pin-" + (p.kind || "case") }, this.gPins);
      const key = "pin:" + p.label;
      if (!this._born.has(key)) this._born.set(key, now);
      const age = now - this._born.get(key);
      if (age < 1300) { g.classList.add("fresh"); g.style.setProperty("--age", `${-age.toFixed(0)}ms`); g.style.setProperty("--drop", `${-34 * k}px`); }
      el("circle", { cx: x, cy: y, r: 14 * k, class: "pin-ripple" }, g);
      el("rect", { x: x - 10 * k, y: y - 10 * k, width: 20 * k, height: 20 * k, class: "pin-box" }, g);
      const t = el("text", { x, y: y + 4.5 * k, class: "pin-text", "text-anchor": "middle", style: `font-size:${11 * k}px` }, g);
      t.textContent = p.label;
    }
  }
}

// Scale bar in CSS pixels that stays honest at every zoom level.
export function scaleBar(node, mpp) {
  const target = 120 * mpp;
  const nice = [25, 50, 75, 100, 150, 200, 300, 500, 1000].find((m) => m >= target * 0.6) || 1000;
  const px = nice / mpp;
  node.innerHTML = `<div class="sb-bar" style="width:${px.toFixed(0)}px"><span></span></div>
    <div class="sb-ticks" style="width:${px.toFixed(0)}px"><span>0</span><span>${nice / 2}</span><span>${nice} m</span></div>`;
}

// "Map | Satellite" switch over a map. The choice is remembered on this device. onchange(kind) lets
// the page swap its credit line (the satellite photos need their own attribution).
export function basemapToggle(container, map, onchange) {
  const box = document.createElement("div");
  box.className = "map-toggle";
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", "Map background");
  box.innerHTML = `<button type="button" data-k="plain">Map</button><button type="button" data-k="satellite" title="Satellite photo underneath (needs internet; photo date varies)">Satellite</button>`;
  const set = (k) => {
    map.setBasemap(k);
    try { localStorage.setItem("rf.basemap", k); } catch { /* private mode: not remembered */ }
    box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.k === map.basemap)));
    if (onchange) onchange(map.basemap);
  };
  box.querySelectorAll("button").forEach((b) => (b.onclick = () => set(b.dataset.k)));
  container.appendChild(box);
  let saved = "plain";
  try { saved = localStorage.getItem("rf.basemap") || "plain"; } catch { /* ignore */ }
  set(saved);
  return box;
}
