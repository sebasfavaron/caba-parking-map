// Offline: the page and its data come from this cache when there is no signal.
// Page: network first, so a new deploy shows up on the next open. Data: the cached copy at once, refreshed
// in the background. Map tiles: kept as you look at them, up to TILE_MAX, oldest dropped first.
const V = 'v1';
const CORE = `core-${V}`, DATA = `data-${V}`, TILES = 'tiles', TILE_MAX = 3000;
const SHELL = ['/', '/manifest.webmanifest', '/icons/icon-192.png'];
const DATA_FILES = ['/kerbs.json', '/risk.json', '/extras.json', '/places.json'];

self.addEventListener('install', e => {
  e.waitUntil((async () => {
    await (await caches.open(CORE)).addAll(SHELL);
    const d = await caches.open(DATA);
    await Promise.all(DATA_FILES.map(u => d.add(u).catch(() => {})));
    self.skipWaiting();
  })());
});
self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (![CORE, DATA, TILES, 'ext'].includes(k)) await caches.delete(k);
    await self.clients.claim();
  })());
});

async function networkFirst(req, cacheName, key) {
  const c = await caches.open(cacheName);
  try {
    const r = await fetch(req);
    if (r.ok) c.put(key || req, r.clone());
    return r;
  } catch (err) {
    const hit = await c.match(key || req, { ignoreSearch: true });
    if (hit) return hit;
    throw err;
  }
}
async function staleWhileRevalidate(req, cacheName, e) {
  const c = await caches.open(cacheName);
  const hit = await c.match(req, { ignoreSearch: true });
  const fresh = fetch(req).then(r => { if (r.ok || r.type === 'opaque') c.put(req, r.clone()); return r; });
  if (hit) { e.waitUntil(fresh.catch(() => {})); return hit; }
  return fresh;
}
let trimming = false;
async function trimTiles() {
  if (trimming) return; trimming = true;
  try {
    const c = await caches.open(TILES), keys = await c.keys();
    for (let i = 0; i < keys.length - TILE_MAX; i++) await c.delete(keys[i]);
  } finally { trimming = false; }
}
async function cacheFirstTile(req, e) {
  const c = await caches.open(TILES);
  const hit = await c.match(req);
  if (hit) return hit;
  const r = await fetch(req);
  if (r.ok || r.type === 'opaque') { e.waitUntil(c.put(req, r.clone()).then(trimTiles)); }
  return r;
}

self.addEventListener('fetch', e => {
  const req = e.request; if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin === location.origin) {
    if (u.pathname.startsWith('/api/')) return;
    if (req.mode === 'navigate') { e.respondWith(networkFirst(req, CORE, '/')); return; }
    if (u.pathname.endsWith('.json')) { e.respondWith(staleWhileRevalidate(req, DATA, e)); return; }
    e.respondWith(networkFirst(req, CORE)); return;
  }
  if (u.hostname === 'tile.openstreetmap.org') { e.respondWith(cacheFirstTile(req, e)); return; }
  // fonts and the holiday list: whatever came last, refreshed when there is signal
  if (/fonts\.(googleapis|gstatic)\.com$|^api\.argentinadatos\.com$/.test(u.hostname)) { e.respondWith(staleWhileRevalidate(req, 'ext', e)); return; }
});
