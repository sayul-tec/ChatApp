/* ChatApp service worker - keeps the app shell available offline. */
"use strict";

const CACHE = "chatapp-shell-v57";
const SHELL = [
  "./",
  "./index.html",
  "./style.css",
  "./theme-init.js",
  "./app.js",
  "./community.js",
  "./call.js",
  "./voice.js",
  "./e2ee.js",
  "./vendor/vodozemac/kinsh_vodozemac_wasm.js",
  "./vendor/vodozemac/kinsh_vodozemac_wasm_bg.wasm",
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

/* App-icon badge: numbers 1-99, then a plain dot above 99. */
async function setAppBadgeCount(count) {
  const n = Number(count);
  const value = Number.isFinite(n) ? Math.max(0, Math.floor(n)) : 0;
  try {
    if (!self.navigator) return;
    if (value <= 0) {
      if (self.navigator.clearAppBadge) await self.navigator.clearAppBadge();
    } else if (value > 99) {
      if (self.navigator.setAppBadge) await self.navigator.setAppBadge();
    } else if (self.navigator.setAppBadge) {
      await self.navigator.setAppBadge(value);
    }
  } catch { /* Badging API is optional. */ }
}

async function visibleFocusedWindow() {
  try {
    const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    return clients.find((client) =>
      client.focused && client.visibilityState === "visible"
    ) || null;
  } catch {
    return null;
  }
}

/* Background push. The page is not running here, so everything needed to
   display and route the notification must come from the push payload. */
self.addEventListener("push", (e) => {
  let payload = {};
  try {
    payload = e.data ? e.data.json() : {};
  } catch {
    payload = { title: "ChatApp", body: e.data ? e.data.text() : "" };
  }
  const data = payload.data || {};
  const title = payload.title || "ChatApp";
  const body = payload.body || "You have a new message.";
  const url = payload.url || "/web/";
  const tag = data.message_id || data.dm_id || data.channel_id || "chatapp";
  const badge = Number.isFinite(Number(payload.badge)) ? Number(payload.badge) : 0;
  e.waitUntil((async () => {
    await setAppBadgeCount(badge);
    // If the user is already looking at ChatApp, the page owns the toast and
    // app badge. Otherwise show the notification and let it stay in the tray
    // until the user reads the message or dismisses it.
    const focused = await visibleFocusedWindow();
    if (focused) return;
    await self.registration.showNotification(title, {
      body,
      icon: "/web/icons/icon-192.png",
      badge: "/web/icons/icon-192.png",
      tag: String(tag),
      renotify: true,
      data: { url, ...data, badge },
    });
  })());
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const target = (e.notification.data && e.notification.data.url) || "/web/";
  const badge = Number(e.notification.data && e.notification.data.badge) || 0;
  e.waitUntil((async () => {
    // The destination chat will recalculate the exact count after it loads.
    await setAppBadgeCount(badge > 1 ? badge - 1 : 0);
    const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const targetUrl = new URL(target, self.location.origin).href;
    for (const client of clients) {
      try {
        if (new URL(client.url).origin !== self.location.origin) continue;
        await client.focus();
        if ("navigate" in client) await client.navigate(targetUrl);
        return;
      } catch { /* try the next client */ }
    }
    if (self.clients.openWindow) await self.clients.openWindow(targetUrl);
  })());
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
