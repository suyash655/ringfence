// RingFence field app service worker: keeps the app itself usable without signal.
// - App files: network first (so updates arrive), cached copy when offline.
// - /api/public/area (district buildings for the map): cached copy first, refreshed in the background.
// - Every other /api call: network only. The app saves visits on the phone itself (localStorage)
//   and sends them later, so no report is ever replayed from this cache.
const CACHE = "rf-field-v4"; // bump on every app change so phones take the new files
const SHELL = ["./", "index.html", "field.js", "field.css", "manifest.webmanifest", "icon.svg", "icon-192.png",
  "../js/map.js", "../css/tokens.css", "../css/app.css", "../css/motion.css"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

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
  e.respondWith(fetch(req).then((r) => {
    if (r.ok || r.type === "opaque") caches.open(CACHE).then((c) => c.put(req, r.clone()));
    return r;
  }).catch(() => caches.match(req, { ignoreSearch: true }).then((hit) => hit || caches.match("index.html"))));
});
