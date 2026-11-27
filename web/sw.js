// Minimal service worker for home-screen install. Plan B has no web push endpoint.
self.addEventListener("install", e => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(clients.claim()));
