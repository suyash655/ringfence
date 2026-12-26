// RingFence field app service worker: keeps the app itself usable without signal.
// - App files: network first (so updates arrive), cached copy when offline.
// - /api/public/area (district buildings for the map): cached copy first, refreshed in the background.
// - Every other /api call: network only. The app saves visits on the phone itself (localStorage)
//   and sends them later, so no report is ever replayed from this cache.
const CACHE = "rf-field-v5"; // bump on every app change so phones take the new files
const SHELL = ["./", "index.html", "field.js", "field.css", "manifest.webmanifest", "icon.svg", "icon-192.png",
  "../js/map.js", "../css/tokens.css", "../css/app.css", "../css/motion.css"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// The saved copy. ignoreVary: the server answers "Vary: Origin", and a <script type="module"> request has
// an Origin header the saved copy was fetched without, so without it field.js is never found offline.
const saved = (req) => caches.match(req, { ignoreSearch: true, ignoreVary: true });

// Network first; the saved copy when there is no signal, or when a weak signal gives no answer in 4 s.
// The page itself may stand in for another address, never for a script, style or font.
async function networkThenCache(e, req) {
  const net = fetch(req).then((r) => {
    if (r.ok || r.type === "opaque") {
      const copy = r.clone();
      e.waitUntil(caches.open(CACHE).then((c) => c.put(req, copy)));
    }
    return r;
  });
  const first = await Promise.race([net.catch(() => null), new Promise((ok) => setTimeout(ok, 4000, null))]);
  if (first) return first;
  return (await saved(req)) || (req.mode === "navigate" ? await saved("index.html") : null) || net;
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin === location.origin && url.pathname === "/api/public/area") {
    e.respondWith(caches.open(CACHE).then(async (c) => {
      const hit = await c.match(req);
      const net = fetch(req).then((r) => { if (r.ok) c.put(req, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
    return;
  }
  if (url.origin === location.origin && url.pathname.startsWith("/api/")) return; // network only
  const isFont = url.hostname.endsWith("fonts.googleapis.com") || url.hostname.endsWith("fonts.gstatic.com");
  if (url.origin !== location.origin && !isFont) return;
  e.respondWith(networkThenCache(e, req));
});
