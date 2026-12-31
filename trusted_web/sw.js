/* ChatApp service worker - keeps the app shell available offline. */
"use strict";

const CACHE = "chatapp-shell-v40";
const SHELL = [
  "./",
  "./index.html",
  "./style.css",
  "./app.js",
  "./community.js",
  "./call.js",
  "./manifest.json",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
];

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches.open(CACHE)
      // One flaky asset must not leave the new shell with an empty cache.
      .then((c) => Promise.allSettled(SHELL.map((url) => c.add(url))))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    const hadOldShell = keys.some((k) => k.startsWith("chatapp-shell-") && k !== CACHE);
    await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
    await self.clients.claim();
    if (!hadOldShell) return;
    // New web assets were deployed: reload open clients so they use them now.
    const clients = await self.clients.matchAll({ type: "window" });
    for (const client of clients) {
      try { await client.navigate(client.url); } catch { /* unsupported */ }
    }
  })());
});

self.addEventListener("message", (e) => {
  if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  let url;
  try { url = new URL(req.url); } catch { return; }
  if (url.origin !== location.origin) return;
  // Never interfere with the API, websockets or uploads.
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/ws") || url.pathname.startsWith("/uploads/")) return;
  if (!url.pathname.startsWith("/web/") && url.pathname !== "/") return;

  // Network-first: online clients always get the newest mobile layout and
  // JS. The cache is only the offline fallback, not a stale copy.
  e.respondWith((async () => {
    try {
      const resp = await fetch(req);
      if (resp && resp.ok) {
        const copy = resp.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => { });
        return resp;
      }
      // The srv.us tunnel occasionally answers 502/503 while it reconnects.
      // A previously cached shell is much better than a broken page.
      if (resp && [502, 503, 504].includes(resp.status)) {
        const hit = await caches.match(req, { ignoreSearch: true });
        if (hit) return hit;
        if (req.mode === "navigate") {
          const shell = await caches.match("./index.html", { ignoreSearch: true });
          if (shell) return shell;
        }
      }
      return resp;
    } catch {
      const hit = await caches.match(req, { ignoreSearch: true });
      if (hit) return hit;
      if (req.mode === "navigate") {
        const shell = await caches.match("./index.html", { ignoreSearch: true });
        if (shell) return shell;
      }
      return Response.error();
    }
  })());
});
