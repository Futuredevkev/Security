# Reward Notice SMS Adapter

Status: **Implemented and locally tested** (Branch `09`, `codex/reward-sms`).
Maturity default: `locally_tested`. External provider validation (`provider_tested`) and live customer operations (`live_enabled`) require the business owner to choose and contract an SMS provider, complete local legal and carrier compliance checks, and explicitly certify the host configuration.

## 1. Supported Contracts and Dependencies

`commercial/reward_sms.py` implements `NoticeTransport` (`commercial/reward_notices.py`) and `VerificationSender` (`commercial/contact_preferences.py`) using only the Python 3.11 standard library (`http.client`, `ssl`, `urllib.parse`, `hmac`, `hashlib`, `base64`, `json`). No third-party SMS SDK or HTTP client dependency is added.

Two HTTPS TLS 1.2+ provider contracts are supported via `SmsSettings.provider`:

1. **`twilio_v2010`** (Twilio Programmable Messaging REST API version `2010-04-01`):
   - **Send**: `POST {base_url}/2010-04-01/Accounts/{account_sid}/Messages.json` (`application/x-www-form-urlencoded`, HTTP Basic Auth with `account_sid` + Auth Token or rotatable API Key SID `SK...` + API Key Secret). Requires either `from_number` (E.164 or GSM alphanumeric sender ID) or `messaging_service_sid` (`MG...`), never both.
   - **Outbound reconciliation**: `GET {base_url}/2010-04-01/Accounts/{account_sid}/Messages/{MessageSid}.json` validated against `^(?:SM|MM)[0-9a-fA-F]{32}$`, `account_sid`, and `sid`.
   - **Optional signed webhooks**: `X-Twilio-Signature` HMAC-SHA1 verification (`verify_twilio_signature()`) over full callback URL plus sorted form parameters, with `AccountSid` match and replay skew window. When using an API Key SID for outbound calls, a dedicated `webhook_secret` (the Account Auth Token) is required for inbound verification.
   - **Capabilities and limits**: Twilio enforces a 1,600-character technical ceiling (`21617`) and recommends staying at or below 320 characters; `POST` returns `queued`/`accepted` (not final handset delivery) and does not provide an `Idempotency-Key` header in v2010. Alphanumeric sender IDs do not support two-way `STOP` replies on many carriers and are unsupported in the US/Canada; prefer an E.164 number or `MessagingServiceSid` with Advanced Opt-Out.
2. **`generic_https`** (provider-agnostic HTTPS JSON SMS gateway):
   - **Send**: `POST {base_url}{send_path}` (`application/json; charset=utf-8`, Bearer token or Basic Auth, `Idempotency-Key` header, deterministic `client_ref = sms:<first32>`).
   - **Outbound reconciliation**: optional `GET {base_url}{status_path}?idempotency_key=...&provider_ref=...` allowing private installations to reconcile `unknown_outcome` and `provider_accepted` states without exposing any inbound port.
   - **Optional signed webhooks**: HMAC-SHA256 verification (`verify_generic_sms_signature()`) over `<timestamp>.<raw_body>` with a dedicated `webhook_secret` and 300-second replay window.

**Pending business decision before live use**: each installation must select its SMS vendor (Twilio or a regional Uruguay/local carrier gateway implementing `generic_https`), provision a dedicated sender or Messaging Service, and keep `maturity="locally_tested"` until sandbox tests pass.

## 2. Configuration, Secret Custody, and Rotation

Empty reference templates live in:

- [sms.example.json](../../commercial/deployment/sms.example.json)
- [sms-credentials.example.json](../../commercial/deployment/sms-credentials.example.json)

Secrets remain strictly in backend host files (`0600`) outside `store.db`, outside `private_keyring_file`, outside `private_photos_dir`, and outside `commercial/web/`:

1. Write or atomically rotate SMS secrets from the local console without putting secrets in command-line arguments:

```bash
python -m commercial.admin set-sms-credentials /etc/commerce/sms-credentials.json --credential-id c2 --with-webhook-secret
```

2. Validate configuration, TLS CA bundle, sender mode, segment caps, and credential separation offline without sending traffic or printing secrets:

```bash
python -m commercial.admin check-sms-config /etc/commerce/private.json
```

When `credentials_file` is configured, `SmsNoticeTransport`, `SmsVerificationSender`, and callback verifiers reload credentials per operation so rotated tokens take effect without restarting the service. Reusing `Settings.secret` as `auth_secret` or `webhook_secret` is rejected. Missing or unreadable credential files fail closed with `transient_failed` (`sms_credentials_unavailable`) without losing awards or blocking sales.

All HTTP connections require `https://` (`TLSv1.2+`, `ssl.CERT_REQUIRED`, `check_hostname=True`), reject plaintext `http://`, refuse HTTP `3xx` redirects (`sms_redirect_rejected`) so `Authorization` headers cannot leak, and cap response reads at 64 KiB.

## 3. Maturity Labels and Live Egress Gate

| Maturity | Allowed Network Target | Meaning |
| --- | --- | --- |
| `implemented` | None (all sends refused) | Adapter code present, not certified for testing |
| `locally_tested` (default) | Loopback only (`127.0.0.1`, `::1`, `localhost`) | Verified against local TLS HTTPS harness; external hosts refused (`live_egress_not_certified`) |
| `provider_tested` | Configured sandbox or provider gateway | Verified by the operator against a real provider sandbox |
| `live_enabled` | Configured production SMS gateway | Explicitly authorized by the business owner after legal and carrier checks |

`reward_dispatch_policy` controls (`rehearsal=true`, `paused=true`, `sms_enabled=false`, and `rehearsal_customers`) remain enforced above the adapter maturity gate. `SmsNoticeTransport.send()` refuses any `DispatchMessage` with `rehearsal=true` (`rehearsal_guard`).

## 4. Segment Control, Cost Guardrails, and Privacy

- **Exact 3GPP TS 23.038 (GSM-7) vs UCS-2 segmentation (`analyze_sms_segments()`)**:
  - **GSM-7**: 160 septets for a single segment, 153 septets per concatenated segment; extension characters (`^ { } \ [ ~ ] | €` and `\f`) count as 2 septets and are never split across segment boundaries.
  - **UCS-2 / UTF-16**: triggered by any non-GSM-7 character (including Spanish `á`, `í`, `ó`, `ú`, smart punctuation, or emoji): 70 code units for a single segment, 67 per concatenated segment; non-BMP surrogate pairs count as 2 units and are never split across boundaries.
  - **Spanish accent cost awareness**: Rioplatense neutral copy such as `"Tenés una novedad de ... Consultá tu portal habitual o acercate al local."` contains `á`, which uses UCS-2 (2 segments by default). Setting `gsm7_cost_optimize=true` opts into lossless GSM-7 transliteration of Latin accents outside GSM-7 (`á`->`a`, `í`->`i`, `ó`->`o`, `ú`->`u`) to fit into 1 GSM-7 segment, reducing carrier segment fees by half without modifying default accented text for installations that prefer exact diacritics.
  - **Hard local ceilings**: `max_segments` (default `2`, range `1..4`) and `max_chars` (default `320`, range `70..640`) are enforced before any network call; exceeding either fails locally with `permanent_rejected` (`sms_segment_limit_exceeded`). `estimated_segment_cost_minor` and `cost_currency` provide operator cost visibility in `check-sms-config` without introducing billing logic.
- **Lock-screen-safe copy and zero PII leakage**:
  - Reward SMS contains only neutral text with no prize title, monetary amount, redemption QR/code, peer ranking, or private details. Portal URLs are included only when `Settings.portal_origin` passes strict public HTTPS validation (never `localhost`, RFC 1918 IPs, or `.local`).
  - Verification OTP SMS is generated only on authenticated `contact_verify_request` submissions, contains only the 6-digit single-use code and expiry duration, states it cannot sign in or redeem prizes, and includes zero links.
  - Raw provider error strings (which in Twilio often echo the recipient phone number) are never persisted or logged; only sanitized numeric or machine-readable reason tokens are stored.
- **Data transferred externally**: When live SMS delivery is enabled, the configured SMS provider and downstream mobile carriers receive the sender identity, E.164 destination phone number, and neutral message text (or 6-digit phone verification code). No email addresses, photos, sales history, or prize proofs leave the local host.

## 5. Exact Outcome, Polling, and Opt-Out Mapping

| Provider Event / Response | Mapped `TransportOutcome` | Retry / Fallback / Suppression |
| --- | --- | --- |
| `2xx` with `queued`, `accepted`, `sending`, `sent` | `provider_accepted` (never `delivery_confirmed`) | Complete for send; final delivery requires outbound `reconcile()` / `poll_accepted_sms_dispatches()` or a signed status callback |
| `2xx` or poll/callback with `delivered` | `delivery_confirmed` | Terminal confirmed delivery |
| Connect/TLS/cert failure, `401`/`403`, `408`, `429` (`Retry-After`), `5xx`, `3xx` redirect, Twilio `20429`/`30001`/`30002`/`30003` on send | `transient_failed` | Retried with jittered exponential backoff; never suppresses the recipient |
| Twilio `21610` or generic `opted_out` / `sms_stop` | `permanent_rejected` (`sms_recipient_opted_out`) | Always records encrypted org-wide `provider_opt_out` (`sms_stop`); triggers authorized fallback under `preferred_with_fallback` |
| Twilio `21211`, `21614`, `30005`, `30006` or generic `invalid_number`/`landline` | `permanent_rejected` | Records `provider_hard_bounce` (`hard_bounce`) only when `trust_provider_invalid_number=true`; triggers authorized fallback |
| Connection drop or timeout after POST request transmitted | `unknown_outcome` (`sms_response_lost`) | Never blind-retried and never blind-fallback; `generic_https` carries `client_ref` for outbound `reconcile()`, while `twilio_v2010` awaits owner reconciliation |

- **Private-network outbound polling**: Private installations should keep `status_callback_url=null` and never open inbound internet ports. Use `reward_notices.reconcile_unknown_dispatches()` and `reward_notices.poll_accepted_dispatches()`, both scheduled by `RewardDispatcher`, to query outbound delivery status over TLS.
- **Authenticated STOP/START processing**: When the optional [callback receiver](callbacks.md) is running, `apply_verified_sms_opt_out_in_tx()` verifies HMAC signatures, replay skew, `AccountSid`, and `installation_id`. A verified `STOP` (or Spanish `BAJA`/`ALTO`/`DETENER`) records encrypted org-wide `sms_stop` suppression, immediately revokes matching verified SMS consents, and cancels pending SMS dispatches while keeping the award and local portal inbox intact. A verified `START`/`UNSTOP` lifts only the prior provider suppression and **never** auto-grants consent (`consent_auto_granted=false`).

## 6. Operational Costs and Offline Resilience

- **Potential external costs**: Per-segment SMS carrier termination fees (international routes such as Uruguay `+598` are billed per segment and double when UCS-2 is triggered), dedicated E.164 sender or Messaging Service lease fees, and optional regional sender registration fees (e.g., A2P 10DLC where applicable).
- **Offline resilience**: If internet connectivity or the SMS gateway is unavailable, counter checkout (`sales.Counter._sale`), local portal inbox creation (`reward_portal_notice`), award viewing, and counter redemption continue unaffected. Pending SMS dispatches back off cleanly within bounded retry limits without blocking POS transactions.
