// Lab-23 Versioned Service Worker (instant repeat loads & offline resilience on GitHub Pages)
const SHELL_CACHE = 'lab23-shell-dd84933cb9';
const MEDIA_CACHE = 'lab23-media-v1';
const DATA_CACHE = 'lab23-data-v1';
const PRECACHE_SHELL = ['./', './index.html'];
const PRECACHE_MEDIA = [
  './favicon.svg',
  './assets/img/home.webp',
  './assets/img/folio0.webp',
  './assets/img/atlas.png',
  './assets/img/trace.png'
];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const [shell, media] = await Promise.all([caches.open(SHELL_CACHE), caches.open(MEDIA_CACHE)]);
    await Promise.allSettled(PRECACHE_SHELL.map(u => shell.add(new Request(u, { cache: 'reload' }))));
    await Promise.allSettled(PRECACHE_MEDIA.map(async u => {
      if (!(await media.match(u))) await media.add(u);
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter(n => n.startsWith('lab23-shell-') && n !== SHELL_CACHE).map(n => caches.delete(n)));
    await self.clients.claim();
  })());
});

async function networkWithTimeout(req, ms) {
  const ctrl = new AbortController();
  const tm = setTimeout(() => ctrl.abort(), ms);
  try {
    return await fetch(req, { signal: ctrl.signal });
  } finally {
    clearTimeout(tm);
  }
}

async function handleNavigation(req) {
  const shell = await caches.open(SHELL_CACHE);
  const netPromise = fetch(req, { cache: 'no-cache' }).then(resp => {
    if (resp && resp.ok && resp.type === 'basic') {
      shell.put('./index.html', resp.clone()).catch(() => {});
      return resp;
    }
    return null;
  }).catch(() => null);

  // Race fresh network (2.4s cap) against instant cached shell so slow China links never stall white!
  const cached = await shell.match('./index.html') || await caches.match('./index.html');
  if (!cached) {
    const net = await netPromise;
    return net || new Response('离线状态下暂无缓存页面，请联网后刷新。', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  const fastNet = await Promise.race([
    netPromise,
    new Promise(r => setTimeout(() => r(null), 2400))
  ]);
  return fastNet || cached;
}

async function cacheFirstMedia(req) {
  const cache = await caches.open(MEDIA_CACHE);
  const hit = await cache.match(req);
  if (hit) return hit;
  const resp = await fetch(req);
  if (resp && resp.ok && resp.type === 'basic') {
    cache.put(req, resp.clone()).catch(() => {});
  }
  return resp;
}

async function cacheFirstData(req, url) {
  const cache = await caches.open(DATA_CACHE);
  const hit = await cache.match(req);
  if (hit) return hit;
  const resp = await fetch(req);
  if (resp && resp.ok && resp.type === 'basic') {
    await cache.put(req, resp.clone()).catch(() => {});
    // Evict older content-hashed versions of the same data file path so vault.js never duplicates disk space
    const keys = await cache.keys();
    await Promise.all(keys.filter(k => {
      const ku = new URL(k.url);
      return ku.pathname === url.pathname && ku.search !== url.search;
    }).map(k => cache.delete(k)));
  }
  return resp;
}

async function networkFirstData(req) {
  const cache = await caches.open(DATA_CACHE);
  const netPromise = fetch(req, { cache: 'no-cache' }).then(resp => {
    if (resp && resp.ok && resp.type === 'basic') {
      cache.put(req, resp.clone()).catch(() => {});
      return resp;
    }
    return null;
  }).catch(() => null);
  const cached = await cache.match(req);
  if (!cached) return (await netPromise) || fetch(req);
  const fastNet = await Promise.race([netPromise, new Promise(r => setTimeout(() => r(null), 1800))]);
  return fastNet || cached;
}

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.endsWith('/sw.js') || url.pathname.includes('/docs/')) return;

  if (req.mode === 'navigate' || url.pathname === '/' || url.pathname.endsWith('/index.html')) {
    event.respondWith(handleNavigation(req));
  } else if (url.pathname.endsWith('/assets/data/games.js')) {
    event.respondWith(networkFirstData(req));
  } else if (url.pathname.includes('/assets/img/')) {
    event.respondWith(cacheFirstMedia(req));
  } else if (url.pathname.includes('/assets/data/')) {
    event.respondWith(cacheFirstData(req, url));
  }
});
