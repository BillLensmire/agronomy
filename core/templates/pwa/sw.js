/* RegenAgro service worker — offline copies of pages you've opened, cached app files, and push notifications.
   Rendered by core.views.service_worker so the cache name follows the app's asset version. */
const VERSION = "{{ version }}";
const STATIC = "static-" + VERSION;
const PAGES = "pages-v1";
const OFFLINE = "/offline/";
const PRECACHE = [OFFLINE, "{{ css }}", "{{ js }}", "{{ htmx }}", "{{ icon }}"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(STATIC).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((k) => k.startsWith("static-") && k !== STATIC).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});

/* ---- Offline write queue: log forms (new observation, Brix, harvest, field test, application) that fail for lack of
   a connection are kept in IndexedDB on this device and sent when the phone is back online. ---- */
const QUEUE_PATH = /^\/f\/[^/]+\/(garden\/(observations|brix|harvests|field-tests)|inputs\/applications)\/new\/$/;
const DB = "regenagro-queue";

function db() {
  return new Promise((ok, fail) => {
    const r = indexedDB.open(DB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore("q", { keyPath: "id", autoIncrement: true });
    r.onsuccess = () => ok(r.result);
    r.onerror = () => fail(r.error);
  });
}
async function qAll() {
  const d = await db();
  return new Promise((ok) => { const r = d.transaction("q").objectStore("q").getAll(); r.onsuccess = () => ok(r.result); r.onerror = () => ok([]); });
}
async function qPut(item) {
  const d = await db();
  return new Promise((ok, fail) => { const t = d.transaction("q", "readwrite"); t.objectStore("q").put(item); t.oncomplete = ok; t.onerror = () => fail(t.error); });
}
async function qDel(id) {
  const d = await db();
  return new Promise((ok) => { const t = d.transaction("q", "readwrite"); t.objectStore("q").delete(id); t.oncomplete = ok; t.onerror = ok; });
}
async function tell() {
  const n = (await qAll()).length;
  for (const c of await self.clients.matchAll({ includeUncontrolled: true })) c.postMessage({ type: "queue", count: n });
}
async function flush() {
  let sent = 0;
  for (const item of await qAll()) {
    const body = new FormData();
    for (const [k, v] of item.fields) body.append(k, v);
    try {
      const r = await fetch(item.url, { method: "POST", body, credentials: "same-origin" });
      const signedOut = new URL(r.url).pathname.startsWith("/accounts/login");
      if (r.ok && !signedOut) { await qDel(item.id); sent++; }
      else if (r.status >= 400 && r.status < 500 && !signedOut && r.status !== 403) await qDel(item.id);  // will never succeed
    } catch (err) { break; }  // still offline
  }
  await tell();
  return sent;
}
async function queueIt(req) {
  const fd = await req.formData();
  const fields = [];
  for (const [k, v] of fd.entries()) fields.push([k, v]);  // text and photo Blobs are both storable
  await qPut({ url: req.url, fields, saved: Date.now() });
  await tell();
  if (self.registration.sync) { try { await self.registration.sync.register("flush-queue"); } catch (err) {} }
  return new Response(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<body style="font-family:system-ui;max-width:32rem;margin:2rem auto;padding:0 1rem"><h2>📥 Saved on this phone</h2>
<p>You're offline. This entry will be sent automatically when you're back online.</p>
<p><a href="javascript:history.go(-2)">Log another</a></p>`, { status: 200, headers: { "Content-Type": "text/html; charset=utf-8" } });
}
self.addEventListener("sync", (e) => { if (e.tag === "flush-queue") e.waitUntil(flush()); });

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method === "POST" && url.origin === location.origin && QUEUE_PATH.test(url.pathname)) {
    e.respondWith((async () => {
      const copy = req.clone();
      try { return await fetch(req); } catch (err) { return queueIt(copy); }
    })());
    return;
  }
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (/^\/(admin|api|accounts\/logout|files)\//.test(url.pathname) || url.searchParams.has("poll")) return;

  if (url.pathname.startsWith("/static/")) {  // cache first, refresh in the background
    e.respondWith(caches.open(STATIC).then(async (c) => {
      const hit = await c.match(req, { ignoreSearch: true });
      const net = fetch(req).then((r) => { if (r.ok) c.put(req, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
    return;
  }

  if (req.mode === "navigate") {  // network first; keep a copy for offline
    e.respondWith((async () => {
      try {
        const r = await fetch(req);
        const c = await caches.open(PAGES);
        if (new URL(r.url).pathname.startsWith("/accounts/login")) {
          await caches.delete(PAGES);  // signed out: forget the pages saved on this device
        } else if (r.ok && r.type === "basic" && !r.redirected) {
          c.put(req, r.clone());
        }
        return r;
      } catch (err) {
        return (await caches.match(req, { cacheName: PAGES })) || (await caches.match(OFFLINE)) ||
          new Response("Offline", { status: 503, headers: { "Content-Type": "text/plain" } });
      }
    })());
  }
});

self.addEventListener("message", (e) => {
  if (e.data === "clear-pages") e.waitUntil(caches.delete(PAGES));
  if (e.data === "flush-queue") e.waitUntil(flush());
  if (e.data === "queue-count") e.waitUntil(tell());
});

self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data ? e.data.json() : {}; } catch (err) { data = { title: "RegenAgro", body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(data.title || "RegenAgro", {
    body: data.body || "",
    icon: "{{ icon192 }}",
    badge: "{{ badge }}",
    tag: data.tag || undefined,
    renotify: !!data.tag,
    data: { url: data.url || "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const target = new URL(e.notification.data && e.notification.data.url || "/", location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    for (const w of list) {
      if (new URL(w.url).origin === location.origin && "focus" in w) return w.focus().then((c) => c.navigate(target));
    }
    return self.clients.openWindow(target);
  }));
});
