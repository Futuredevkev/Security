import { request } from "./api";

export type BrowserPushSubscriptionData = {
  endpoint: string;
  p256dh: string;
  auth: string;
};

export function isPushSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    window.isSecureContext &&
    "Notification" in window &&
    "serviceWorker" in navigator &&
    "PushManager" in window
  );
}

/** On iPhone and iPad, only a page opened from the home screen receives push. */
export function needsHomeScreen(): boolean {
  const apple =
    /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  return apple && !matchMedia("(display-mode: standalone)").matches;
}

export function currentNotificationPermission():
  NotificationPermission | "unsupported" {
  if (!isPushSupported()) return "unsupported";
  return Notification.permission;
}

export function urlBase64ToUint8Array(
  base64Url: string,
): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const base64 = (base64Url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const buffer = new ArrayBuffer(raw.length);
  const output = new Uint8Array(buffer);
  for (let i = 0; i < raw.length; i += 1) {
    output[i] = raw.charCodeAt(i);
  }
  return output;
}

export function arrayBufferToBase64Url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function extractSubscriptionKeys(
  sub: PushSubscription,
): BrowserPushSubscriptionData {
  const rawP256dh = sub.getKey ? sub.getKey("p256dh") : null;
  const rawAuth = sub.getKey ? sub.getKey("auth") : null;
  if (rawP256dh && rawAuth) {
    return {
      endpoint: sub.endpoint,
      p256dh: arrayBufferToBase64Url(rawP256dh),
      auth: arrayBufferToBase64Url(rawAuth),
    };
  }
  const serialized = sub.toJSON();
  const p256dh = serialized.keys?.p256dh ?? "";
  const auth = serialized.keys?.auth ?? "";
  if (!sub.endpoint || !p256dh || !auth) {
    throw new Error("push_subscribe_failed");
  }
  return { endpoint: sub.endpoint, p256dh, auth };
}

async function existingPushSubscription(): Promise<PushSubscription | null> {
  if (!isPushSupported()) return null;
  try {
    const registration = await navigator.serviceWorker.getRegistration("/");
    if (!registration || !registration.pushManager) return null;
    return await registration.pushManager.getSubscription();
  } catch {
    return null;
  }
}

export async function getCurrentBrowserPushEndpoint(): Promise<string | null> {
  const sub = await existingPushSubscription();
  return sub?.endpoint ?? null;
}

export async function unsubscribeBrowserPush(): Promise<void> {
  const sub = await existingPushSubscription();
  if (!sub) return;
  try {
    await sub.unsubscribe();
  } catch {
    /* Best-effort browser cleanup on shared devices. */
  }
}

export async function subscribeBrowserPush(
  vapidPublicKey: string,
): Promise<BrowserPushSubscriptionData> {
  if (!isPushSupported()) {
    throw new Error("push_unsupported");
  }
  let permission: NotificationPermission = Notification.permission;
  if (permission === "default") {
    permission = await Notification.requestPermission();
  }
  if (permission === "denied") {
    throw new Error("permission_denied");
  }
  if (permission !== "granted") {
    throw new Error("permission_dismissed");
  }

  const registration = await navigator.serviceWorker.register("/sw.js", {
    scope: "/",
    updateViaCache: "none",
  });
  const ready = await Promise.race([
    navigator.serviceWorker.ready.then((r) => r),
    new Promise<ServiceWorkerRegistration>((resolve) =>
      setTimeout(() => resolve(registration), 3000),
    ),
  ]);
  const manager = ready.pushManager ?? registration.pushManager;
  if (!manager) {
    throw new Error("push_unsupported");
  }

  const appKey = urlBase64ToUint8Array(vapidPublicKey);
  const existing = await manager.getSubscription();
  if (existing) {
    const existingKey = existing.options?.applicationServerKey;
    let sameKey = false;
    if (existingKey) {
      const existingBytes = new Uint8Array(existingKey);
      sameKey =
        existingBytes.length === appKey.length &&
        existingBytes.every((val, idx) => val === appKey[idx]);
    }
    if (sameKey) {
      return extractSubscriptionKeys(existing);
    }
    try {
      await existing.unsubscribe();
    } catch {
      /* Replace stale browser subscription cleanly. */
    }
  }

  const created = await manager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: appKey,
  });
  return extractSubscriptionKeys(created);
}

export async function syncBrowserPushOnSession(csrf: string): Promise<void> {
  const sub = await existingPushSubscription();
  if (!sub || !sub.endpoint) return;
  try {
    const res = await request<{
      linked: boolean;
      subscription_id: string | null;
    }>("account", { action: "push_sync_device", endpoint: sub.endpoint }, csrf);
    if (!res.linked) {
      await sub.unsubscribe().catch(() => undefined);
    }
  } catch {
    /* Non-blocking session startup sync; server remains authoritative. */
  }
}
