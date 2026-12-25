# Reward Web Push Adapter (RFC 8291, RFC 8292, RFC 8030)

Status: **Implemented and locally tested** (Branch `11`, `codex/reward-push`).
Not yet tested against live browser push services (`provider_tested`) and **not enabled for live operations** (`live_enabled`).

## 1. Standards Basis and Maturity Posture

| Stage | Meaning | Runtime Behavior |
| --- | --- | --- |
| `implemented` | Code present, not yet locally validated | Blocks all outbound pushes (`channel_not_tested`) |
| `locally_tested` (default) | Verified against local loopback HTTPS TLS contract servers | Accepts and dials loopback endpoints only; blocks external push hosts (`live_egress_not_certified`) |
| `provider_tested` | Verified with real browser subscriptions against an allowlisted push service (FCM, Mozilla Autopush, Apple Web Push, or Windows WNS) | Allows port 443 public HTTPS endpoints matching `allowed_endpoint_hosts`; blocks loopback |
| `live_enabled` | Approved for production after real browser testing and local legal review | Sends only when `reward_dispatcher=true`, policy unpaused, `rehearsal=false`, `push_enabled=true`, and the customer has both an active linked device and explicit `push` consent |

- **Standards implemented directly with installed libraries**:
  - **RFC 8291** (`aes128gcm` message encryption): Ephemeral ECDH on P-256 (`SECP256R1`), HKDF-SHA256 (`WebPush: info`, `Content-Encoding: aes128gcm`, `Content-Encoding: nonce`), AES-128-GCM with `0x02` final-record delimiter, and 86-byte `aes128gcm` header, verified against RFC 8291 Appendix A test vectors using `cryptography` (already required by private profiles; zero new dependencies).
  - **RFC 8292** (VAPID): `Authorization: vapid t=<ES256 JWT>, k=<base64url P-256 public key>` with `aud` set to the push endpoint origin, `sub` set to the configured `mailto:` or public `https://` URI, and `exp` strictly under 24 hours (default 12 hours).
  - **RFC 8030** (Web Push HTTP delivery): HTTPS `POST` over TLS 1.2+ with `Content-Encoding: aes128gcm`, mandatory `TTL`, `Urgency`, and `Topic` (`notice_id[:32]`).
  - **Honest delivery semantics**: HTTP `201 Created` (or `200`/`202`) from a push service maps strictly to `provider_accepted`, never `delivery_confirmed`. Because RFC 8030 defines no outbound status-polling endpoint, `reconcile()` returns `None` honestly and leaves ambiguous post-send timeouts as `unknown_outcome` for operator review.

## 2. VAPID Key Custody and Configuration

- VAPID private scalars (`private_key_d`) are never stored in `store.db`, frontend bundles, environment dumps, or version control.
- Empty templates live in `commercial/deployment/push.example.json` and `commercial/deployment/push-credentials.example.json`.
- Generate or rotate a VAPID P-256 keypair atomically with `0600` permissions and validate offline:
  ```bash
  python -m commercial.admin init-push-vapid-keys /secure/path/push-vapid-credentials.json --credential-id v1
  python -m commercial.admin check-push-config /secure/path/settings.json
  ```
- `Settings.boundaries()` isolates `credentials_file` and optional `ca_file` from `store.db`, `private_keyring_file`, `private_photos_dir`, and `commercial/web`. Reusing `Settings.secret` as `private_key_d` is rejected.
- Missing or unreadable VAPID files fail closed (`transient_failed` with `push_credentials_unavailable` on sends; `503 push_unconfigured` on new subscriptions) without breaking sales, portal inbox viewing, or reward redemption.

## 3. Subscription Encryption, SSRF Protection, and Shared Devices

- **Encrypted at rest (`020_push_subscriptions.sql`)**: Every linked browser's `endpoint`, `p256dh`, and `auth` secret are encrypted with `PrivateCipher` (`AES-256-GCM`, purpose `commercial-private-push-v1`, scope-bound AAD including org, branch, customer, and subscription ID). Organization-scoped lookup uses a keyed blind index (`endpoint_hmac`), rotated alongside profiles during `rotate-private-keys`.
- **SSRF and DNS-rebinding defense**:
  - Subscription endpoints must use `https://`, contain a non-root subscription path, and pass strict host validation against `allowed_endpoint_hosts` (defaults: `fcm.googleapis.com`, `push.services.mozilla.com`, `web.push.apple.com`, `notify.windows.com`) on port 443 in `provider_tested`/`live_enabled` modes.
  - Before dialing TLS, the sender resolves the endpoint hostname via `socket.getaddrinfo`, rejects any non-global IP address (RFC 1918, link-local `169.254.0.0/16`, loopback outside `locally_tested`, multicast, reserved), and dials the validated IP directly while preserving strict TLS 1.2+ SNI and certificate hostname verification (`_PinnedHttpsConnection`). Redirects (`3xx`) are never followed.
- **Independent consent and voluntary linking**: Linking a compatible browser requires portal password reauthentication and never grants `(purpose, "push")` consent automatically. Customers without a phone number or email can still link a portal browser, and customers without a compatible browser retain full portal inbox and in-person pickup flows.
- **Strict revocation and shared-device handling**:
  - Signing out (`logout`) revokes subscriptions bound to the logged-out `session_hash` and unsubscribes the browser locally.
  - Account closure (`close`), private profile erasure (`private_clear`), portal recovery (`activate`), `push`/`all` opt-out, and database `restore` immediately revoke active push subscriptions and cancel pending push dispatches.
  - If Titular A forgets to sign out on a shared browser and Titular B signs in, the portal automatically runs `push_sync_device` with the browser's existing endpoint: the server revokes Titular A's subscription (`shared_device_reassigned`), cancels A's pending push dispatches if no active devices remain, and returns a strictly neutral response to Titular B so B's browser unsubscribes locally without enumerating A.
- **Lock-screen privacy and Service Worker isolation**:
  - Push payloads contain only neutral lock-screen-safe copy (`title`, `body`, `tag`, relative `url: "/"`), never prize titles, monetary values, QR/pickup codes, customer names, or rankings.
  - The portal Service Worker (`/sw.js`, built from `commercial/web/portal/public/sw.js` and integrity-verified by `commercial/deployment/package.py`) is served strictly from the portal origin with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and unchanged strict CSP. It never caches private responses or session tokens.

## 4. Push Service Response Mapping and Offline Resilience

| Push Service HTTP Status | Mapped Outcome | Subscription & Fallback Behavior |
| --- | --- | --- |
| `200`, `201`, `202` | `provider_accepted` (`push_accepted`) | Updates `last_used_ts`; never marked `delivery_confirmed` |
| `404`, `410` | `permanent_rejected` (`push_subscription_expired`) if no sibling device accepted | Immediately marks the expired subscription `state='expired'`; if another device accepted, overall dispatch succeeds while the dead device is cleaned up; if all devices expired, triggers authorized fallback under `preferred_with_fallback` |
| `429` | `transient_failed` (`push_rate_limited`) | Retries with bounded exponential backoff honoring `Retry-After` |
| `401`, `403` | `transient_failed` (`push_vapid_rejected`) | Retries after backoff so operator can fix VAPID keys or clock skew |
| `408`, `5xx` | `transient_failed` (`push_http_<status>`) | Bounded exponential backoff; never deletes valid subscriptions |
| `3xx` | `transient_failed` (`push_redirect_rejected`) | Never follows redirects |
| `400`, `413`, `415`, `422` | `permanent_rejected` | Non-retryable request failure; triggers authorized fallback if configured |
| Timeout/drop after request body transmitted | `unknown_outcome` (`push_response_ambiguous`) | Never blind-retried and never blind-fallback; awaits owner `resolve_unknown` |

- **Operational costs and connectivity**: Standard browser Web Push services (FCM, Mozilla Autopush, Apple Web Push) do not charge per-message carrier fees, though outbound HTTPS access to the browser's push service is required at delivery time.
- **Offline resilience**: Counter sales, local portal inbox notices, award viewing, and counter redemption remain fully operational when internet access is unavailable. Pending push dispatches back off safely without holding SQLite locks, and counter redemption cancels any queued push automatically.
