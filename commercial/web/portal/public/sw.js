/* Minimal portal-only Web Push Service Worker (zero cache storage of private data). */

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let title = "Update";
  let body = "Open your portal or visit the store.";
  let tag = "reward-notice";
  let url = "/";

  if (event.data) {
    try {
      const parsed = event.data.json();
      if (parsed && typeof parsed === "object") {
        if (typeof parsed.title === "string" && parsed.title.trim()) {
          title = parsed.title.trim().slice(0, 120);
        }
        if (typeof parsed.body === "string" && parsed.body.trim()) {
          body = parsed.body.trim().slice(0, 240);
        }
        if (
          typeof parsed.tag === "string" &&
          /^[A-Za-z0-9_-]{1,48}$/.test(parsed.tag)
        ) {
          tag = parsed.tag;
        }
        if (
          typeof parsed.url === "string" &&
          parsed.url.startsWith("/") &&
          !parsed.url.startsWith("//")
        ) {
          url = parsed.url;
        }
      }
    } catch {
      /* Keep neutral fallback copy on malformed push payloads. */
    }
  }

  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      tag,
      data: { url },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const rawUrl =
    event.notification &&
    event.notification.data &&
    typeof event.notification.data.url === "string"
      ? event.notification.data.url
      : "/";
  const safePath =
    rawUrl.startsWith("/") && !rawUrl.startsWith("//") ? rawUrl : "/";
  const target = new URL(safePath, self.location.origin).href;

  event.waitUntil(
    self.clients
      .matchAll({ type: "window", includeUncontrolled: true })
      .then((windowClients) => {
        for (const client of windowClients) {
          if (
            typeof client.url === "string" &&
            client.url.startsWith(self.location.origin) &&
            "focus" in client
          ) {
            return client.focus();
          }
        }
        if (self.clients.openWindow) {
          return self.clients.openWindow(target);
        }
        return undefined;
      }),
  );
});
