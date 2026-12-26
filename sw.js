const CACHE_NAME = "nifty50-terminal-pwa-v1";
const STATIC_ASSETS = [
  "/manifest.json",
  "/icon-192.png",
  "/icon-512.png",
  "/logo.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (STATIC_ASSETS.includes(url.pathname)) {
    event.respondWith(
      caches.match(req).then((cached) => cached || fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return res;
      }))
    );
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() =>
        new Response(
          "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><title>Offline — Nifty 50 Terminal</title></head><body style='font-family:sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;background:#f6f4ef;color:#14171f;text-align:center;padding:24px'><div><h2>You are offline</h2><p>Reconnect to the internet to load live charts and scans.</p><button onclick='location.reload()' style='padding:10px 18px;border:0;border-radius:8px;background:#14171f;color:#fff;font-weight:700;cursor:pointer'>Retry</button></div></body></html>",
          { headers: { "Content-Type": "text/html; charset=utf-8" } }
        )
      )
    );
  }
});
