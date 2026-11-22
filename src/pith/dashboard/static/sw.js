// Offline reading: keep the last good copy of the page and of read-only API responses in this
// browser, and serve it when Pith is not running. Writes are never intercepted.
const CACHE = "pith-offline-v1";
// Never kept: settings/secrets, model lists, big blobs, and queries (stale answers would mislead).
const SKIP = /^\/api\/(config|providers|models|blob|search|ask)(\/|$)/;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  const page = url.pathname === "/" && !url.search; // "/?token=…" is the sign-in redirect: pass through
  if (!page && !(url.pathname.startsWith("/api/") && !SKIP.test(url.pathname))) return;
  event.respondWith(serve(req, page ? "/" : url.pathname + url.search));
});

async function serve(req, key) {
  const cache = await caches.open(CACHE);
  try {
    const res = await fetch(req);
    if (res.status === 200) await cache.put(key, res.clone()); // never a 401/500
    return res;
  } catch {
    const hit = await cache.match(key);
    if (!hit) return Response.error();
    const headers = new Headers(hit.headers);
    headers.set("X-Pith-Offline", "1");
    return new Response(hit.body, { status: hit.status, statusText: hit.statusText, headers });
  }
}
