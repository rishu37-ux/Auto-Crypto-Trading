// PWA service worker: app ka dhaancha (HTML/CSS/JS) cache, data (/api) hamesha live.
const CACHE = "cryptobot-v4";
const SHELL = ["/static/style.css", "/static/app.js", "/static/agents.js", "/static/icons/icon-192.png", "/login"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return; // trading data kabhi cache nahi
  // network first, offline par cache
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok && url.origin === location.origin && url.pathname.startsWith("/static/")) {
      const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy));
    }
    return r;
  }).catch(() => caches.match(e.request)));
});
