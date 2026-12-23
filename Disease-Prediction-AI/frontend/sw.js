const CACHE_NAME = 'health-ai-v2';
const ASSETS = [
  './', 'index.html', 'style.css', 'config.js', 'app.js', 'manifest.json',
  'icons/icon-192.png', 'icons/icon-512.png', 'vendor/chart.umd.js',
  'vendor/fontawesome/css/all.min.css', 'vendor/fontawesome/webfonts/fa-solid-900.woff2'
];
const ASSET_URLS = new Set(ASSETS.map((path) => new URL(path, self.registration.scope).href));

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((names) =>
    Promise.all(names.filter((name) => name !== CACHE_NAME).map((name) => caches.delete(name)))));
});

// Network first, cache only as offline fallback. Only the app's own files are
// handled: patient data from the API is never cached.
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET' || !ASSET_URLS.has(event.request.url)) return;
  event.respondWith(
    fetch(event.request).then((response) => {
      if (response.ok) {
        const copy = response.clone();
        event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy)));
      }
      return response;
    }).catch(() => caches.match(event.request))
  );
});
