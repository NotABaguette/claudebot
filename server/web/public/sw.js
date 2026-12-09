// Forge web app service worker. It only keeps the app itself (its page and built files) so the app opens
// fast and offline-ish. It never touches API calls or live streams: anything outside /app/ goes to the
// network untouched.
const CACHE = "forge-app-v1";

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith("/app/")) return;
  if (url.pathname.startsWith("/app/assets/")) {
    // built files have content hashes in their names: cache first
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const hit = await cache.match(req);
        if (hit) return hit;
        const res = await fetch(req);
        if (res.ok) cache.put(req, res.clone());
        return res;
      }),
    );
    return;
  }
  if (req.mode === "navigate" || url.pathname === "/app/" || url.pathname === "/app/index.html") {
    // the page: network first (so updates show up), the cached copy when offline
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE);
        try {
          const res = await fetch(req);
          if (res.ok) cache.put("/app/", res.clone());
          return res;
        } catch {
          return (await cache.match("/app/")) ?? Response.error();
        }
      })(),
    );
  }
});
