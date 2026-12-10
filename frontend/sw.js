// AYUSHBridge 2.0 Safe Static-Only Service Worker
// SECURITY: Never caches API responses, HTML portals, patient records, skin photos, or auth state.

const STATIC_CACHE = 'ayushbridge-static-v2';
const SAFE_STATIC_ASSETS = [
  '/shared/styles.css',
  '/shared/api.js',
  '/shared/auth.js',
  '/shared/icon.svg',
  '/manifest.json',
  '/privacy',
  '/terms'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then((cache) => cache.addAll(SAFE_STATIC_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== STATIC_CACHE).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never intercept API endpoints, uploads, FHIR endpoints, or HTML portal routes
  if (
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/fhir') ||
    url.pathname.startsWith('/patient') ||
    url.pathname.startsWith('/user') ||
    url.pathname.startsWith('/admin') ||
    url.pathname === '/' ||
    url.pathname === '/login'
  ) {
    return;
  }

  if (SAFE_STATIC_ASSETS.includes(url.pathname)) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const networkFetch = fetch(req)
          .then((res) => {
            if (res && res.ok) {
              const copy = res.clone();
              caches.open(STATIC_CACHE).then((c) => c.put(req, copy));
            }
            return res;
          })
          .catch(() => cached);
        return cached || networkFetch;
      })
    );
  }
});
