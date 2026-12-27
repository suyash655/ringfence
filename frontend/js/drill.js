// RingFence field drill kit (officer page). Vanilla JS, no build step.
// SECURITY: text from the API goes through esc() before innerHTML. Phone sign-in codes live only in
// this page's memory (S.codes): never written to storage, never logged.
import { SurveyMap, esc, scaleBar } from "./map.js";

const $ = (id) => document.getElementById(id);
const S = { district: null, drills: [], drill: null, codes: null, codesFor: null, map: null, timer: null, busy: false };

async function api(path, opts = {}) {
  const r = await fetch(path, {
    credentials: "same-origin",
    method: opts.method || (opts.body !== undefined ? "POST" : "GET"),
    headers: opts.body !== undefined ? { "Content-Type": "application/json" } : {},
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (r.status === 401) { showLogin(); throw new Error("login needed"); }
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) throw Object.assign(new Error(data?.error?.message || r.statusText), { code: data?.error?.code });
  return data;
}

function toast(msg, ok = true) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "d-toast" + (ok ? " ok" : "");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.add("hidden"), ok ? 4000 : 8000);
}

async function act(btn, label, fn) {
  if (S.busy) return;
  S.busy = true;
  const was = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = label + "…"; }
  try { await fn(); } catch (e) { if (e.message !== "login needed") toast(label + " failed: " + e.message, false); }
  finally { S.busy = false; if (btn) { btn.disabled = false; btn.textContent = was; } }
}

const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "–");
const num = (v, unit = "") => (v === null || v === undefined ? '<span class="na">not yet</span>' : `<span class="num">${esc(v)}</span>${unit}`);

// ---------- login ------------------------------------------------------------------------------------
function showLogin() {
  const box = $("login");
  if (!box.classList.contains("hidden")) return;
  box.innerHTML = `<form id="lf" class="login"><div class="label">Officer log-in</div>
    <p class="note">The drill kit is for the district officer. Use the console password.</p>
    <div class="row"><input id="pw" type="password" autocomplete="current-password" placeholder="password" required aria-label="Password">
    <button class="primary" type="submit">Log in</button></div></form>`;
  box.classList.remove("hidden");
  $("lf").onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: $("pw").value }) }).catch(() => null);
    if (!r) return toast("RingFence cannot be reached. Check the connection and try again.", false);
    if (r.status === 401) return toast("Wrong password", false);
    if (!r.ok) return toast((await r.json().catch(() => null))?.error?.message || `Log-in failed (${r.status})`, false);
    box.classList.add("hidden");
    box.innerHTML = "";
    boot();
  };
}

// ---------- 1 · area ---------------------------------------------------------------------------------
function renderArea() {
  const d = S.district;
  $("area-now").innerHTML = d ? `<span class="k">Active district</span><b>${esc(d.name)}</b>
    <span class="k">Mapped buildings</span><span class="num">${esc(d.buildings)}</span>
    <span class="k">Centre</span><span class="num">${d.centre_lat != null ? `${d.centre_lat.toFixed(5)}, ${d.centre_lon.toFixed(5)}` : "–"}</span>
    <span class="k">Source</span><span>${d.source === "seed" ? "seeded demo district" : "set up from a place search"}</span>` : "…";
}

async function search() {
  const q = $("q").value.trim();
  if (q.length < 2) return;
  await act($("b-search"), "Search", async () => {
    const r = await api(`/api/places?q=${encodeURIComponent(q)}`);
    $("results").innerHTML = r.items.map((p, i) => `<li><span>${esc(p.name)}</span><span class="num">${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}</span>
      <button type="button" data-i="${i}">Set up drill area here</button></li>`).join("") || '<li class="note">No place found.</li>';
    $("results").querySelectorAll("[data-i]").forEach((b) => (b.onclick = () => setupArea(r.items[+b.dataset.i], b)));
    $("area-msg").textContent = r.attribution;
  });
}

async function setupArea(place, btn) {
  const msg = $("area-msg");
  const t0 = Date.now();
  // the download can take minutes when OpenStreetMap is busy: say so, and count the seconds
  const tick = setInterval(() => {
    msg.textContent = `Fetching the real buildings from OpenStreetMap… ${Math.round((Date.now() - t0) / 1000)} s. `
      + "Usually under a minute; when their server is busy RingFence keeps trying for up to about 3 minutes.";
  }, 1000);
  try {
    await act(btn, "Fetching real buildings", async () => {
      const body = { name: place.name, lat: place.lat, lon: place.lon };
      for (const k of ["country_code", "country", "context"]) if (place[k]) body[k] = place[k];
      let r;
      try {
        r = await api("/api/districts", { body });
      } catch (e) {
        if (e.code !== "buildings_unavailable") throw e;
        clearInterval(tick);
        // not a RingFence fault and not the officer's: keep the place and offer a retry, no lost search
        msg.innerHTML = `<span class="d-busy">OpenStreetMap's building server is busy right now</span> (tried for
          ${Math.round((Date.now() - t0) / 1000)} s). Nothing was changed. Wait a few minutes, then
          <button type="button" id="b-retry-area">Try ${esc(place.name.split(",")[0])} again</button>.
          Set the area up well before the testers leave.`;
        $("b-retry-area").onclick = () => setupArea(place, $("b-retry-area"));
        return;
      }
      msg.textContent = "";
      toast(r.reused ? `Re-opened ${r.name} (already set up here)` : `${r.name}: ${r.buildings} real buildings loaded`);
      $("results").innerHTML = "";
      await loadAll();
    });
  } finally {
    clearInterval(tick);
  }
}

function here() {
  return new Promise((ok, no) => {
    if (!navigator.geolocation) return no(new Error("this browser has no location"));
    if (!window.isSecureContext) return no(new Error("location needs HTTPS or localhost"));
    navigator.geolocation.getCurrentPosition((p) => ok(p.coords), (e) => no(new Error(e.message || "location refused")),
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 });
  });
}

async function areaHere() {
  await act($("b-here"), "Finding this computer", async () => {
    const c = await here();
    await setupArea({ name: `Drill area near ${c.latitude.toFixed(5)}, ${c.longitude.toFixed(5)}`, lat: c.latitude, lon: c.longitude }, null);
  });
}

// ---------- 2 · setup --------------------------------------------------------------------------------
async function createDrill(e) {
  e.preventDefault();
  await act($("b-create"), "Creating drill", async () => {
    const body = { teams: +$("i-teams").value, cases: +$("i-cases").value, radius_m: +$("i-radius").value,
      doors_per_team: +$("i-doors").value, name: $("i-name").value.trim() || null };
    const how = $("i-meet").value;
    if (how === "here") { const c = await here(); Object.assign(body, { lat: c.latitude, lon: c.longitude }); }
    if (how === "typed") {
      const m = $("i-latlon").value.match(/(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)/);
      if (!m) throw new Error("type the meeting point as: latitude, longitude");
      Object.assign(body, { lat: +m[1], lon: +m[2] });
    }
    $("setup-msg").textContent = "Placing cases and planning: up to ~30 seconds…";
    let r;
    try { r = await api("/api/drill", { body }); } catch (e) { $("setup-msg").textContent = ""; throw e; }
    S.codes = r.codes; S.codesFor = r.id;
    $("setup-msg").textContent = `${r.name}: ${r.cases_placed.length} synthetic cases, ${r.teams.length} team(s), plan ${r.plan?.status || "none"}.`;
    toast("Drill created. Print the team cards now: the codes are shown once.");
    await loadAll(r.id);
  });
}

// ---------- 3 · drill --------------------------------------------------------------------------------
function renderDrillList() {
  const sel = $("i-drill");
  sel.innerHTML = S.drills.map((d) => `<option value="${esc(d.id)}">${esc(d.name)} · ${esc(d.district)} · ${d.ended_at ? "ended " + hhmm(d.ended_at) : "running"}</option>`).join("")
    || '<option value="">No drill yet</option>';
  if (S.drill) sel.value = S.drill.id;
}

async function loadDrill(id) {
  if (!id) {
    S.drill = null;
    $("s-drill").classList.add("empty-drill");
    $("drill-head").innerHTML = '<p class="note">No drill yet. Set one up in step 2.</p>';
    $("b-end").disabled = true;
    return;
  }
  $("s-drill").classList.remove("empty-drill");
  S.drill = await api(`/api/drill/${encodeURIComponent(id)}`);
  renderHead();
  await renderApprove();
  renderCards();
  drawMap().catch(() => { $("d-map").innerHTML = '<p class="note map-msg">The map could not load; the numbers below still work.</p>'; });
  await loadDebrief();
  clearInterval(S.timer);
  if (!S.drill.ended_at) S.timer = setInterval(() => { if (document.visibilityState === "visible") loadDebrief().catch(() => {}); }, 20000);
}

function renderHead() {
  const d = S.drill;
  const status = { set_up: "set up · not sent yet", dispatched: "sent to teams", ended: "ended" }[d.status] || d.status;
  $("drill-head").innerHTML = `<span class="k">Status</span><b class="st-${esc(d.status)}">${esc(status)}</b>
    <span class="k">Area</span><span>${esc(d.district.name)}</span>
    <span class="k">Meeting point</span><span class="num">${d.centre[0].toFixed(5)}, ${d.centre[1].toFixed(5)}</span>
    <span class="k">Cases within</span><span class="num">${Math.round(d.radius_m)} m</span>
    <span class="k">Rings</span><span>${d.rings.map((r) => `${esc(r.label)} <span class="num">${r.buildings}</span> bldgs`).join(" · ")}</span>
    <span class="k">Teams</span><span>${d.teams.map((t) => `${esc(t.name)}: <span class="num">${t.doors_today}</span> doors${t.phone_signed_in_at ? " · phone in " + hhmm(t.phone_signed_in_at) : ""}`).join("<br>")}</span>
    ${d.notes.length ? `<span class="k">Rules relaxed</span><span class="sig">${d.notes.map(esc).join("<br>")}</span>` : ""}
    <span class="k">Data</span><span class="note">${esc(d.data)}</span>`;
  $("b-end").disabled = !!d.ended_at;
  $("b-codes").disabled = !!d.ended_at;
}

async function renderApprove() {
  const d = S.drill, box = $("approve");
  const p = d.plan;
  if (!p) { box.innerHTML = '<p class="note">No plan saved.</p>'; return; }
  if (d.ended_at) { box.innerHTML = `<p class="note">Drill ended ${hhmm(d.ended_at)}. Plan ${esc(p.digest)} is kept for the debrief.</p>`; return; }
  if (p.status === "infeasible") { box.innerHTML = `<p class="sig">No plan meets even the relaxed drill rules. Open the console to see why, or end this drill and try fewer cases or more households per team.</p>`; return; }
  if (p.status === "dispatched" || p.dispatched_at) { box.innerHTML = `<p class="ok-line">Sent to the teams at <span class="num">${hhmm(p.dispatched_at)}</span> · plan <span class="num">${esc(p.digest)}</span>. Phones show their door list on the next refresh (within a minute).</p>`; return; }
  if (p.status === "approved") {
    box.innerHTML = `<p>Plan <span class="num">${esc(p.digest)}</span> is approved.</p><button class="primary" id="b-disp" type="button">Send to teams</button>`;
    $("b-disp").onclick = () => act($("b-disp"), "Sending", async () => { await api(`/api/plans/${p.id}/dispatch`, { body: {} }); toast("Sent to the teams"); await loadDrill(d.id); });
    return;
  }
  if (p.status !== "draft") { box.innerHTML = `<p class="note">Plan ${esc(p.digest)} is ${esc(p.status)}.</p>`; return; }
  const msgs = await api("/api/messages?limit=30").catch(() => ({ items: [] }));
  const card = msgs.items.find((m) => m.direction === "out" && m.plan_id === p.id);
  box.innerHTML = `<p>Plan <span class="num">${esc(p.digest)}</span> is a draft.</p>
    ${card ? `<div class="label">Approval card (also in the console inbox)</div><pre class="card-msg">${esc(card.body)}</pre>
      <div class="row"><input id="i-code" maxlength="6" placeholder="6-character code" aria-label="Approval code" autocomplete="off" class="code-in">
      <button class="primary" id="b-appr" type="button">Approve</button></div>`
      : '<button class="primary" id="b-req" type="button">Request approval code</button>'}`;
  if ($("b-req")) $("b-req").onclick = () => act($("b-req"), "Requesting", async () => { await api(`/api/plans/${p.id}/request-approval`, { body: {} }); await renderApprove(); });
  if ($("b-appr")) $("b-appr").onclick = () => act($("b-appr"), "Approving", async () => {
    if ($("i-code").value.trim().length !== 6) throw new Error("type the 6-character code from the approval card");
    await api(`/api/plans/${p.id}/approve`, { body: { code: $("i-code").value.trim().toUpperCase(), channel: "web" } });
    toast("Approved");
    S.drill = await api(`/api/drill/${d.id}`);
    await renderApprove();
  });
}

// ---------- team cards -------------------------------------------------------------------------------
function qrSvg(text) {
  if (typeof window.qrcode !== "function") return null;
  const q = window.qrcode(0, "M");
  q.addData(text);
  q.make();
  const n = q.getModuleCount();
  let d = "";
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) d += `M${c + 4} ${r + 4}h1v1h-1z`;
  return `<svg viewBox="0 0 ${n + 8} ${n + 8}" class="qr" role="img" aria-label="QR code that opens the field app and signs in" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><path d="${d}" fill="#15171A"/></svg>`;
}

// The address printed in the QR codes. A phone cannot open "localhost", and GPS and offline mode need
// https, so a plain-http or localhost address gets a warning (see docs/FIELD_TEST.md).
function phoneOrigin() {
  const v = ($("i-origin").value || location.origin).trim().replace(/\/+$/, "");
  let bad = false;
  try { const u = new URL(v); bad = u.protocol !== "https:" || ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname); } catch { bad = true; }
  $("origin-warn").classList.toggle("hidden", !bad);
  return v;
}

function renderCards() {
  const d = S.drill, box = $("cards");
  if (!d || S.codesFor !== d.id || !S.codes) {
    box.innerHTML = `<p class="note no-print">${d?.ended_at ? "This drill has ended; its codes are revoked." : "No codes on this page. Codes are shown once, right after the drill is created. Use Issue new codes to print cards again."}</p>`;
    return;
  }
  const safety = $("i-safety").value.trim();
  const origin = phoneOrigin();
  const doors = Object.fromEntries(d.teams.map((t) => [t.id, t.doors_today]));
  box.innerHTML = S.codes.map((c) => {
    const url = `${origin}/field/#code=${c.code}`;
    const qr = qrSvg(url);
    return `<article class="tcard">
      <header><span class="drill-tag">DRILL · SYNTHETIC</span><span class="num">${esc(d.district.name)}</span></header>
      <h3>${esc(c.team)}</h3>
      <div class="tc-body">${qr || '<div class="qr-miss">QR library did not load. Type the code below.</div>'}
        <div><div class="label">Sign-in code</div><div class="tc-code">${esc(c.code)}</div>
        <div class="label">Doors today</div><div class="tc-n">${doors[c.team_id] ?? "–"}</div>
        <div class="label">Open on the phone</div><div class="num tc-url">${esc(origin)}/field/</div></div></div>
      <ol class="tc-rules"><li>Scan the code, or open the address and type the code.</li>
        <li>Walk to each building. Record the visit <b>from the street</b>: do not knock, do not enter.</li>
        <li>No real patients: every case is SYNTHETIC. Stay on public paths, walk in pairs, stop if unsafe.</li></ol>
      <footer><span class="label">Safety / emergency</span><span class="tc-safety">${safety ? esc(safety) : "&nbsp;"}</span></footer>
      <p class="tc-fine">${esc(d.name)} · code valid until ${esc(new Date(c.expires_at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))} or until the drill ends</p>
    </article>`;
  }).join("");
}

// ---------- map --------------------------------------------------------------------------------------
async function drawMap() {
  const d = S.drill, host = $("d-map");
  const [lat, lon] = d.centre;
  const half = d.radius_m + 220;
  const dlat = half / 110540, dlon = half / (111320 * Math.cos((lat * Math.PI) / 180));
  const bbox = [lat - dlat, lon - dlon, lat + dlat, lon + dlon];
  const fc = await api(`/api/buildings?bbox=${bbox.map((v) => v.toFixed(6)).join(",")}&limit=10000`);
  host.innerHTML = '<div class="scalebar" id="d-sb"></div><p class="credits">Buildings © OpenStreetMap contributors (ODbL)</p>';
  const m = new SurveyMap(host, bbox, { label: "Drill area: meeting point, synthetic cases and their rings" });
  S.map = m;
  m.setBuildings(fc.features.map((f) => ({ coords: f.geometry.coordinates[0], cls: f.properties.status ? "st-" + f.properties.status : "b-out" })));
  m.setRings(d.rings.map((r) => ({ lat: r.lat, lon: r.lon, radius_m: r.radius_m, state: r.state, label: r.label, key: r.id, sub: `${r.buildings} bldgs` })));
  m.setPins([{ lat, lon, label: "M", kind: "case" }]);
  const sb = () => scaleBar($("d-sb"), m.metresPerPixel());
  m.onview = sb;
  sb();
}

// ---------- debrief ----------------------------------------------------------------------------------
async function loadDebrief() {
  if (!S.drill) return;
  const b = await api(`/api/drill/${S.drill.id}/debrief`);
  const tl = b.timeline;
  const steps = [["First case", tl.first_case_at], ["Rings built", tl.rings_built_at], ["Plan saved", tl.plan_saved_at],
    ["Approved", tl.approved_at], ["Sent to teams", tl.dispatched_at], ["First door", tl.first_door_at]];
  const row = (label, f) => `<tr><th>${label}</th>${b.teams.map((t) => `<td>${f(t)}</td>`).join("")}</tr>`;
  $("debrief").innerHTML = `<ol class="timeline">${steps.map(([k, v]) => `<li class="${v ? "on" : ""}"><span class="label">${k}</span><span class="num">${v ? hhmm(v) : "–"}</span></li>`).join("")}</ol>
    <div class="headline"><div><div class="label">First case → first door</div><div class="big">${num(tl.minutes_first_case_to_first_door, " min")}</div></div>
      <div><div class="label">Sent → first door</div><div class="big">${num(tl.minutes_dispatch_to_first_door, " min")}</div></div>
      <div><div class="label">Doors visited</div><div class="big"><span class="num">${b.totals.doors_visited}</span><small> of ${b.totals.doors_planned}</small></div></div>
      <div><div class="label">Offline, then synced</div><div class="big"><span class="num">${b.totals.offline_then_synced}</span><small> of ${b.totals.phone_visits} phone visits</small></div></div></div>
    <table class="ledger"><thead><tr><th></th>${b.teams.map((t) => `<th>${esc(t.team)}</th>`).join("")}</tr></thead><tbody>
      ${row("Doors planned", (t) => num(t.doors_planned))}
      ${row("Visited", (t) => num(t.doors_visited))}
      ${row("Left", (t) => num(t.doors_left))}
      ${row("By status", (t) => esc(Object.entries(t.by_status).map(([k, v]) => `${k} ${v}`).join(" · ") || "–"))}
      ${row("Sent → first door", (t) => num(t.minutes_dispatch_to_first_door, " min"))}
      ${row("Phone visits", (t) => num(t.phone_visits))}
      ${row("Recorded offline, then synced", (t) => num(t.offline_then_synced))}
      ${row("GPS: median phone-to-door", (t) => (t.gps_fixes ? `${num(t.median_gps_distance_m, " m")} <span class="note">(${t.gps_fixes} fixes, median ±${esc(t.median_gps_accuracy_m ?? "?")} m)</span>` : '<span class="na">no GPS sent</span>'))}
      ${row("SICK reports → new cases", (t) => `${num(t.sick_reports)} → ${num(t.new_cases_from_sick)}`)}
      ${row("New cases from the phone", (t) => num(t.new_cases_from_phone))}
    </tbody></table>
    <ul class="note">${b.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`;
  $("deb-upd").textContent = `updated ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}${S.drill.ended_at ? "" : " · refreshes every 20 s"}`;
}

// ---------- boot -------------------------------------------------------------------------------------
async function loadAll(pick) {
  const [district, list] = await Promise.all([api("/api/district"), api("/api/drill")]);
  S.district = district;
  S.drills = list.items;
  renderArea();
  const id = pick || S.drill?.id || list.active || list.items[0]?.id;
  S.drill = id ? { id } : null;
  renderDrillList();
  $("b-create").disabled = !!list.active;
  if (list.active && !$("setup-msg").textContent) $("setup-msg").textContent = "A drill is running in this district: end it before creating another.";
  await loadDrill(id);
}

async function boot() {
  try { await loadAll(); } catch (e) { if (e.message !== "login needed") toast(e.message, false); }
}

$("b-search").onclick = search;
$("q").onkeydown = (e) => { if (e.key === "Enter") search(); };
$("b-here").onclick = areaHere;
$("f-setup").onsubmit = createDrill;
$("i-meet").onchange = () => $("i-latlon").classList.toggle("hidden", $("i-meet").value !== "typed");
$("i-drill").onchange = () => act(null, "Loading drill", () => loadDrill($("i-drill").value));
$("i-safety").oninput = renderCards;
$("i-origin").value = location.origin;
$("i-origin").onchange = renderCards;
$("b-print").onclick = () => { if (!S.codes || S.codesFor !== S.drill?.id) return toast("No codes on this page: issue new codes first", false); window.print(); };
$("b-codes").onclick = () => {
  if (!S.drill || !confirm("Issue new codes for every team of this drill? The old codes and signed-in phones stop working.")) return;
  act($("b-codes"), "Issuing codes", async () => {
    const r = await api(`/api/drill/${S.drill.id}/codes`, { body: {} });
    S.codes = r.codes; S.codesFor = r.id;
    toast("New codes: print the cards now");
    await loadDrill(r.id);
  });
};
$("b-end").onclick = () => {
  if (!S.drill || !confirm("End this drill? Every phone code of the drill is revoked, its rings and cases are closed, and the district's own teams are switched back on. The data stays for the debrief.")) return;
  act($("b-end"), "Ending", async () => {
    const r = await api(`/api/drill/${S.drill.id}/end`, { body: {} });
    S.codes = null;
    toast(`Drill ended · ${r.revoked_codes} phone code(s) revoked`);
    await loadAll(r.id);
  });
};
boot();
