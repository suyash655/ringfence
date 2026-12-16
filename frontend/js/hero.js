// RingFence home page story. No library: a 2D canvas draws REAL OpenStreetMap footprints of Munhava
// (frontend/data/hero_munhava.json) and replays a SYNTHETIC ring response on them
// (frontend/data/hero_story.json, labelled DEMO on screen). Both files come from scripts/bake_hero.py.
// Everything on the map is a pure function of the scroll position, so scrolling back rewinds it.
// prefers-reduced-motion: each step shows its finished frame; nothing tweens.
(() => {
  "use strict";
  const V = "20261217a";
  const RM = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const COL = { paper: "#F3F0E8", ink: "#15171A", ink2: "#5E584C", rule: "#CEC7B6", bld: "#B8B19F", signal: "#E4570B", done: "#2C7A3F" };
  const clamp01 = (t) => (t < 0 ? 0 : t > 1 ? 1 : t);
  const ease = (t) => 1 - Math.pow(1 - clamp01(t), 3);
  const easeIO = (t) => ((t = clamp01(t)) < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const fmt = (n) => Number(n).toLocaleString("en-US");
  const lerp = (a, b, t) => a + (b - a) * t;

  let story = null; // SYNTHETIC scenario
  let geo = null; // { paths: Path2D[], cx: [], cy: [] } in local metres (x east, y north)
  let stage, canvas, ctx, steps, statusEl;
  let W = 0, H = 0, DPR = 1, free = { x: 0, y: 0, w: 0, h: 0 };
  let queued = false, lastIdx = -1;

  // ---------- numbers from the baked story into the text (all DEMO) ----------
  function fillNumbers() {
    const t = story.totals;
    const vals = {
      ...t,
      code: story.approval_code,
      sha: story.plan_sha256.slice(0, 12) + "…",
      sum_rings: t.ring1 + t.ring2,
      per_team: story.assumptions.doors_per_team_day1,
      revisit: t.visits_locked + t.visits_refused,
    };
    $$("[data-k]").forEach((el) => {
      const v = vals[el.dataset.k];
      if (v != null) el.textContent = typeof v === "number" ? fmt(v) : v;
    });
  }

  // ---------- geometry ----------
  function prepareGeo(gj) {
    const [lon0, lat0] = gj.centre;
    const kx = 111320 * Math.cos((lat0 * Math.PI) / 180), ky = 110540; // same rule as the bake script
    const paths = [], cx = [], cy = [];
    for (const f of gj.features) {
      const ring = f.geometry.coordinates[0];
      const p = new Path2D();
      let sx = 0, sy = 0;
      ring.forEach(([lon, lat], i) => {
        const x = (lon - lon0) * kx, y = (lat - lat0) * ky;
        i ? p.lineTo(x, -y) : p.moveTo(x, -y);
        if (i < ring.length - 1) { sx += x; sy += y; }
      });
      p.closePath();
      paths.push(p);
      cx.push(sx / (ring.length - 1));
      cy.push(sy / (ring.length - 1));
    }
    const n = paths.length;
    const cases = story.cases.map((c) => ({ x: c.x, y: c.y }));
    const dist = (i, c) => Math.hypot(cx[i] - c.x, cy[i] - c.y);
    // ring members sorted by distance, so a sweeping radius reveals them in order
    const rings = story.rings.map((r, k) => r.buildings.map((i) => [i, dist(i, cases[k])]).sort((a, b) => a[1] - b[1]));
    const both = new Uint8Array(n);
    story.both.forEach((i) => (both[i] = 1));
    const routes = story.teams.map((t) => t.route.map((i) => [cx[i], cy[i]]));
    const day1Order = story.visits.map((v) => v.building);
    return { paths, cx, cy, n, cases, rings, both, routes, day1Order, radius: gj.radius_m };
  }

  // ---------- step definitions: camera (metres) + what is shown ----------
  const CLOSE = 620; // final frame: rings in the upper part, the stamp below them
  function cams() {
    const [a, b] = geo.cases;
    const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    return [
      { x: 0, y: 0, span: 2 * geo.radius + 40 },
      { x: a.x, y: a.y, span: 280 },
      { x: a.x, y: a.y, span: 400 },
      { x: mid.x, y: mid.y, span: 560 },
      { x: mid.x, y: mid.y, span: 480 },
      { x: mid.x, y: mid.y, span: 300 },
      { x: mid.x, y: mid.y, span: 300 },
      { x: mid.x, y: mid.y - 0.1 * CLOSE, span: CLOSE },
    ];
  }

  function readScroll() {
    const vh = innerHeight;
    // desktop: cards sit beside the map, so a step plays while its card crosses the screen.
    // phone: cards rest under the map, so a step plays in the gap between two cards.
    const phone = W < 900;
    const line = vh * (phone ? 0.36 : 0.62);
    let idx = 0, p = 0;
    steps.forEach((el, i) => {
      const r = el.getBoundingClientRect();
      if (r.top <= line) { idx = i; p = clamp01((line - r.top) / (phone ? line : r.height * 0.7)); }
    });
    return { idx, p: RM ? 1 : p };
  }

  // ---------- canvas ----------
  function resize() {
    const r = stage.getBoundingClientRect();
    DPR = Math.min(2, window.devicePixelRatio || 1);
    W = r.width; H = r.height;
    canvas.width = Math.round(W * DPR); canvas.height = Math.round(H * DPR);
    if (W >= 900) {
      $(".ov-br").style.top = "";
      const left = Math.min(480, W * 0.4) + 20, right = W >= 1200 ? 360 : 20;
      free = { x: left, y: 20, w: Math.max(200, W - left - right), h: H - 40 };
    } else {
      // phone: the overlays sit on top, the step cards rise from the bottom; the map fits between
      const tr = $(".ov-tr").getBoundingClientRect(), br = $(".ov-br");
      br.style.top = Math.round(tr.height + 16) + "px";
      const top = tr.height + 16 + br.getBoundingClientRect().height + 4, bottom = H * 0.46;
      free = { x: 0, y: top, w: W, h: Math.max(160, H - top - bottom) };
    }
    const st = $("#stamp");
    st.style.left = Math.round(free.x + free.w / 2) + "px";
    st.style.top = Math.round(free.y + free.h * (W >= 900 ? 0.84 : 0.92)) + "px";
    queue();
  }

  let hatchSig = null, hatchInk = null;
  function hatch(color, angle) {
    const s = Math.round(6 * DPR);
    const c = document.createElement("canvas");
    c.width = c.height = s;
    const g = c.getContext("2d");
    g.fillStyle = COL.paper; g.fillRect(0, 0, s, s);
    g.strokeStyle = color; g.lineWidth = 1.6 * DPR;
    g.beginPath();
    if (angle > 0) { g.moveTo(-1, s + 1); g.lineTo(s + 1, -1); g.moveTo(-1, 1); g.lineTo(1, -1); g.moveTo(s - 1, s + 1); g.lineTo(s + 1, s - 1); }
    else { g.moveTo(-1, -1); g.lineTo(s + 1, s + 1); g.moveTo(s - 1, -1); g.lineTo(s + 1, 1); g.moveTo(-1, s - 1); g.lineTo(1, s + 1); }
    g.stroke();
    return ctx.createPattern(c, "repeat");
  }
  function patternAt(pat, scale) {
    try { pat.setTransform(new DOMMatrix().scale(1 / (scale * DPR))); } catch (_) { /* old browser: pattern just scales */ }
    return pat;
  }

  const ST = { OUT: 0, IN: 1, BOTH: 2, DAY1: 3, DONE: 4, LOCKED: 5, REFUSED: 6, SICK: 7 };
  const STATUS = { done: ST.DONE, locked: ST.LOCKED, refused: ST.REFUSED, sick: ST.SICK };

  function render() {
    queued = false;
    const { idx, p } = readScroll();
    updateChrome(idx, p);
    if (!geo) return;

    const C = cams();
    const tCam = idx === 0 ? 1 : easeIO(p / 0.5);
    const from = C[Math.max(0, idx - 1)], to = C[idx];
    const cam = { x: lerp(from.x, to.x, tCam), y: lerp(from.y, to.y, tCam), span: lerp(from.span, to.span, tCam) };
    const scale = Math.min(free.w, free.h) / cam.span; // CSS px per metre
    const ox = free.x + free.w / 2 - cam.x * scale, oy = free.y + free.h / 2 + cam.y * scale;
    const sx = (x) => ox + x * scale, sy = (y) => oy - y * scale;

    // --- state of every building for this scroll position ---
    const r1 = idx < 2 ? 0 : idx === 2 ? 150 * ease(p / 0.85) : 150;
    const r2 = idx < 3 ? 0 : idx === 3 ? 150 * ease((p - 0.2) / 0.65) : 150;
    const state = new Uint8Array(geo.n);
    const inR = [new Uint8Array(geo.n), new Uint8Array(geo.n)];
    const counts = [0, 0];
    [r1, r2].forEach((r, k) => {
      const full = r >= 150;
      for (const [i, d] of geo.rings[k]) {
        if (!full && d > r) break;
        inR[k][i] = 1; counts[k]++;
        state[i] = ST.IN;
      }
    });
    let bothN = 0;
    for (let i = 0; i < geo.n; i++) if (inR[0][i] && inR[1][i]) { bothN++; if (idx < 5) state[i] = ST.BOTH; } // hatch fades once teams move
    const nDay1 = idx < 4 ? 0 : idx === 4 ? Math.round(geo.day1Order.length * ease(p / 0.6)) : geo.day1Order.length;
    for (let k = 0; k < nDay1; k++) state[geo.day1Order[k]] = ST.DAY1;
    const nVisits = idx < 6 ? 0 : idx === 6 ? Math.floor(story.visits.length * clamp01(p / 0.85)) : story.visits.length;
    const tally = { done: 0, locked: 0, refused: 0, sick: 0 };
    for (let k = 0; k < nVisits; k++) { const v = story.visits[k]; state[v.building] = STATUS[v.status]; tally[v.status]++; }

    // --- draw ---
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.fillStyle = COL.paper; ctx.fillRect(0, 0, W, H);
    drawGrid(scale, sx, sy, cam);

    ctx.setTransform(DPR * scale, 0, 0, DPR * scale, DPR * ox, DPR * oy);
    const fills = [COL.bld, COL.ink, patternAt(hatchSig, scale), COL.signal, COL.done, COL.paper, patternAt(hatchInk, scale), COL.signal];
    for (let s = 0; s <= 7; s++) {
      ctx.fillStyle = fills[s];
      if (s >= ST.BOTH) { ctx.strokeStyle = COL.ink; ctx.lineWidth = (s === ST.LOCKED || s === ST.SICK ? 1.6 : 0.8) / scale; }
      for (let i = 0; i < geo.n; i++) {
        if (state[i] !== s) continue;
        ctx.fill(geo.paths[i]);
        if (s === ST.BOTH || s >= ST.LOCKED) ctx.stroke(geo.paths[i]);
      }
    }

    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    // routes (door order per team; lines join doors, not streets)
    if (idx >= 5) {
      const frac = idx === 5 ? ease(p / 0.8) : 1;
      const dashes = [[], [7, 4], [1.5, 4]];
      geo.routes.forEach((pts, t) => {
        const segs = (pts.length - 1) * frac;
        ctx.save();
        ctx.globalAlpha = idx >= 6 ? 0.45 : 1;
        ctx.strokeStyle = COL.ink; ctx.lineWidth = 2; ctx.lineCap = "round"; ctx.lineJoin = "round";
        ctx.setLineDash(dashes[t]);
        ctx.beginPath();
        ctx.moveTo(sx(pts[0][0]), sy(pts[0][1]));
        for (let k = 1; k <= Math.floor(segs); k++) ctx.lineTo(sx(pts[k][0]), sy(pts[k][1]));
        const f = segs - Math.floor(segs), k = Math.floor(segs);
        if (f > 0 && k + 1 < pts.length) ctx.lineTo(sx(lerp(pts[k][0], pts[k + 1][0], f)), sy(lerp(pts[k][1], pts[k + 1][1], f)));
        ctx.stroke();
        ctx.restore();
        const e = pts[pts.length - 1]; // team letter at the end of its door order, clear of the case pin
        if (frac > 0.98) tag(sx(e[0]), sy(e[1]), "ABC"[t]);
      });
    }
    // rings
    [r1, r2].forEach((r, k) => {
      if (r <= 0) return;
      const c = geo.cases[k];
      ctx.beginPath(); ctx.arc(sx(c.x), sy(c.y), r * scale, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(228,87,11,0.06)"; ctx.fill();
      ctx.strokeStyle = COL.signal; ctx.lineWidth = 2.2; ctx.setLineDash([]); ctx.stroke();
      if (r >= 40) label(sx(c.x), sy(c.y) - r * scale, `R${k + 1} · ${Math.round(r)} m`);
    });
    // radius line while ring 1 sweeps
    if (idx === 2 && r1 > 0 && r1 < 150) {
      const c = geo.cases[0];
      ctx.beginPath(); ctx.moveTo(sx(c.x), sy(c.y)); ctx.lineTo(sx(c.x) + r1 * scale, sy(c.y));
      ctx.strokeStyle = COL.ink; ctx.lineWidth = 1; ctx.setLineDash([3, 3]); ctx.stroke(); ctx.setLineDash([]);
    }
    // case pins (drop in)
    if (idx >= 1) pin(sx(geo.cases[0].x), sy(geo.cases[0].y), idx === 1 ? p : 1, story.cases[0].id);
    if (idx >= 3) pin(sx(geo.cases[1].x), sy(geo.cases[1].y), idx === 3 ? p / 0.3 : 1, story.cases[1].id);
    // sick door: a new case reopens the ring
    for (let k = 0; k < nVisits; k++) {
      const v = story.visits[k];
      if (v.status !== "sick") continue;
      const x = sx(geo.cx[v.building]), y = sy(geo.cy[v.building]);
      ctx.beginPath(); ctx.arc(x, y, 11, 0, Math.PI * 2);
      ctx.strokeStyle = COL.signal; ctx.lineWidth = 2.5; ctx.stroke();
      label(x, y - 14, "SICK · new case");
    }

    updateLedger(idx, { counts, bothN, nDay1, nVisits, tally });
    updateScale(scale);
    if (idx !== lastIdx) {
      lastIdx = idx;
      const h = steps[idx].querySelector("h3");
      canvas.setAttribute("aria-label", `Map, DEMO replay on real Munhava building footprints. Step ${idx}: ${h ? h.textContent : ""}`);
    }
  }

  function drawGrid(scale, sx, sy, cam) {
    // 100 m survey grid, clipped to the 400 m study disc
    ctx.save();
    ctx.beginPath(); ctx.arc(sx(0), sy(0), geo.radius * scale, 0, Math.PI * 2);
    ctx.strokeStyle = COL.rule; ctx.lineWidth = 1; ctx.setLineDash([2, 4]); ctx.stroke(); ctx.setLineDash([]);
    ctx.clip();
    ctx.strokeStyle = "rgba(206,199,182,0.55)"; ctx.lineWidth = 1;
    ctx.beginPath();
    for (let m = -geo.radius; m <= geo.radius; m += 100) {
      ctx.moveTo(sx(m), sy(geo.radius)); ctx.lineTo(sx(m), sy(-geo.radius));
      ctx.moveTo(sx(-geo.radius), sy(m)); ctx.lineTo(sx(geo.radius), sy(m));
    }
    ctx.stroke();
    ctx.restore();
    if (cam.span > 700) label(sx(0), sy(geo.radius) - 4, "STUDY AREA · 400 m · REAL OSM FOOTPRINTS", true);
  }

  function label(x, y, text, muted) {
    ctx.font = "500 11px 'IBM Plex Mono', Consolas, monospace";
    const w = ctx.measureText(text).width + 10;
    ctx.fillStyle = COL.paper; ctx.fillRect(x - w / 2, y - 9, w, 17);
    ctx.strokeStyle = muted ? COL.rule : COL.ink; ctx.lineWidth = 1; ctx.strokeRect(x - w / 2 + 0.5, y - 8.5, w - 1, 16);
    ctx.fillStyle = muted ? COL.ink2 : COL.ink; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(text, x, y);
  }
  function tag(x, y, letter) {
    ctx.fillStyle = COL.ink; ctx.fillRect(x - 10, y - 26, 20, 20);
    ctx.fillStyle = COL.paper; ctx.font = "600 15px 'Barlow Condensed', 'Arial Narrow', sans-serif";
    ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(letter, x, y - 15.5);
    ctx.beginPath(); ctx.moveTo(x, y - 6); ctx.lineTo(x, y); ctx.strokeStyle = COL.ink; ctx.lineWidth = 1.5; ctx.stroke();
  }
  function pin(x, y, t, id) {
    t = clamp01(t);
    const drop = RM ? 0 : (1 - ease(t / 0.6)) * 60;
    if (!RM && t > 0.25 && t < 1) { // ripple where the pin lands
      const q = clamp01((t - 0.25) / 0.75);
      ctx.beginPath(); ctx.arc(x, y, 8 + q * 46, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(228,87,11,${(1 - q) * 0.9})`; ctx.lineWidth = 2; ctx.stroke();
    }
    ctx.globalAlpha = RM ? 1 : clamp01(t / 0.2);
    ctx.beginPath(); ctx.moveTo(x, y - drop); ctx.lineTo(x, y - drop - 22);
    ctx.strokeStyle = COL.ink; ctx.lineWidth = 2; ctx.stroke();
    ctx.beginPath(); ctx.arc(x, y - drop, 7, 0, Math.PI * 2);
    ctx.fillStyle = COL.signal; ctx.fill(); ctx.strokeStyle = COL.ink; ctx.lineWidth = 2; ctx.stroke();
    ctx.globalAlpha = 1;
    if (t > 0.6 || RM) label(x, y - drop - 32, id);
  }

  // ---------- HTML chrome: clock, ledger, legend, stamp, scale ----------
  let lastChrome = "";
  function updateChrome(idx, p) {
    const key = idx + ":" + (idx === 7 && p > 0.15);
    if (key === lastChrome) return;
    lastChrome = key;
    $("#clock-k").textContent = steps[idx].dataset.clock || "";
    $$(".legend li[data-from]").forEach((li) => li.toggleAttribute("data-off", idx < +li.dataset.from || idx > +(li.dataset.to || 99)));
    $("#stamp").classList.toggle("on", idx === 7 && (RM || p > 0.15));
  }
  const ledgerEls = {};
  function setV(k, v) {
    const el = ledgerEls[k] || (ledgerEls[k] = $(`[data-v="${k}"]`));
    if (el && el.textContent !== v) el.textContent = v;
    const row = el && el.closest("tr");
    if (row) row.toggleAttribute("data-off", v === "—");
  }
  function updateLedger(idx, s) {
    const t = story.totals, dash = "—";
    setV("cases", idx >= 3 ? "2" : idx >= 1 ? "1" : dash);
    setV("ring1", idx >= 2 ? fmt(s.counts[0]) : dash);
    setV("ring2", idx >= 3 ? fmt(s.counts[1]) : dash);
    setV("both", idx >= 3 ? fmt(s.bothN) : dash);
    setV("unique", idx >= 2 ? fmt(s.counts[0] + s.counts[1] - s.bothN) : dash);
    setV("day1", idx >= 4 ? fmt(s.nDay1) : dash);
    setV("kits", idx >= 4 ? `${fmt(t.kits_in_stock)} / ${fmt(t.kits_day1)}` : dash);
    setV("short", idx >= 4 ? fmt(t.kits_short_day1) : dash);
    setV("visits", idx >= 6 ? `${s.nVisits} / ${t.day1_doors}` : dash);
    setV("tally", idx >= 6 ? `${s.tally.done} · ${s.tally.locked} · ${s.tally.refused} · ${s.tally.sick}` : dash);
  }
  function updateScale(scale) {
    const nice = [25, 50, 100, 200, 500];
    let L = nice[0];
    for (const n of nice) if (n * scale <= 150) L = n;
    $("#sb-bar").style.width = Math.round(L * scale) + "px";
    $("#sb-label").textContent = `${L} m`;
  }

  function queue() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(render);
  }

  // ---------- loading ----------
  const getJSON = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });

  function loadMap() {
    if (loadMap.started) return;
    loadMap.started = true;
    getJSON(`data/hero_munhava.json?v=${V}`)
      .then((gj) => {
        if (!story) throw new Error("story missing");
        geo = prepareGeo(gj);
        hatchSig = hatch(COL.signal, 1);
        hatchInk = hatch(COL.ink, -1);
        statusEl.hidden = true;
        queue();
      })
      .catch(() => {
        statusEl.textContent = "The map could not load. The story still reads: the numbers come from the same DEMO data.";
      });
  }

  function init() {
    stage = $("#stage"); canvas = $("#map"); steps = $$("#steps .step"); statusEl = $("#map-status");
    ctx = canvas.getContext && canvas.getContext("2d");
    if (!ctx || !window.Path2D) { statusEl.textContent = "This browser cannot draw the map. The story text still reads."; return; }
    resize();
    addEventListener("resize", resize);
    addEventListener("scroll", queue, { passive: true });
    getJSON(`data/hero_story.json?v=${V}`)
      .then((s) => {
        story = s;
        fillNumbers();
        queue();
        // lazy-load the footprints when the story is near the screen
        if ("IntersectionObserver" in window) {
          const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); loadMap(); } }, { rootMargin: "900px 0px" });
          io.observe($(".story"));
        } else loadMap();
      })
      .catch(() => { statusEl.textContent = "The demo data could not load. The story text still reads."; });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(queue);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
