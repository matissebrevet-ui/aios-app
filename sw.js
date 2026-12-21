/* AI OS iPhone : l'app s'ouvre sans réseau. Le moteur Python (dossier pyodide/, ~20 Mo) est gardé une fois pour toutes. */
const C = "aios-v2", PY = "aios-pyodide-314.0.8";
const SHELL = ["./", "index.html", "worker.mjs", "phone_runtime.py", "pea.html", "apple-touch-icon.png", "icone.png"];
self.addEventListener("install", e => { self.skipWaiting(); e.waitUntil(caches.open(C).then(c => c.addAll(SHELL))); });
self.addEventListener("activate", e => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k !== C && k !== PY && k !== "aios-fichiers") await caches.delete(k);
  await self.clients.claim();
})()));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (u.origin !== location.origin || e.request.method !== "GET") return;
  if (u.pathname.includes("/pyodide/")) {   // ne change jamais (version fixe) : depuis le cache d'abord
    e.respondWith(caches.open(PY).then(async c => (await c.match(e.request)) ||
      fetch(e.request).then(r => { if (r.ok) c.put(e.request, r.clone()); return r; })));
    return;
  }
  e.respondWith(fetch(e.request).then(r => { const k = r.clone(); caches.open(C).then(c => c.put(e.request, k)); return r; })
    .catch(() => caches.match(e.request, { ignoreSearch: true }).then(r => r || caches.match("index.html"))));
});
