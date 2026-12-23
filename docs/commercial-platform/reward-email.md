# Reward Notice Email Adapter (SMTP)

Status: **Implemented and locally tested** (Branch `08`, `codex/reward-email`).
Maturity default: `locally_tested`. External provider validation (`provider_tested`) and live customer operations (`live_enabled`) require an operator-selected SMTP relay, local legal review, and explicit host certification.

## 1. Protocol Contract and Dependencies

`commercial/reward_email.py` implements `NoticeTransport` (`commercial/reward_notices.py`) and `VerificationSender` (`commercial/contact_preferences.py`) using only the Python 3.11 standard library (`smtplib`, `ssl`, `email.message`, `email.parser`, `email.policy`). No third-party email packages are added.

- **Standards**: RFC 5321 (SMTP), RFC 5322 (Internet Message Format), RFC 8314 (Implicit TLS on port 465 and STARTTLS submission on port 587), RFC 3834 (`Auto-Submitted: auto-generated`), RFC 3463 (Enhanced Mail System Status Codes), and RFC 3464 (Delivery Status Notifications).
- **Mandatory TLS**: `SmtpSettings.security` accepts only `"smtps"` (default, implicit TLS) or `"starttls"` (mandatory explicit upgrade before authentication or mail transfer). Plaintext connections and unverified certificates are unconditionally rejected (`TLSv1.2+`, `ssl.CERT_REQUIRED`, `check_hostname=True`).
- **Sender identity**: Configured per installation via `from_address`, optional `from_name`, optional `reply_to`, and optional `envelope_from`. All addresses pass strict ASCII validation without header control characters. `EHLO` and `Message-ID` use `local_hostname` or the sender domain rather than leaking internal hostnames.

## 2. Configuration, Secret Custody, and Rotation

Empty reference templates live in:

- [smtp.example.json](../../commercial/deployment/smtp.example.json)
- [smtp-credentials.example.json](../../commercial/deployment/smtp-credentials.example.json)

Secrets are kept strictly in backend host files (`0600`) outside SQLite (`store.db`), outside `private_keyring_file`, outside `private_photos_dir`, and outside `commercial/web/`:

1. Write or rotate SMTP credentials on the local console without passing passwords on the command line:

```bash
python -m commercial.admin set-smtp-credentials /etc/commerce/smtp-credentials.json smtp-user --credential-id c2
```

2. Validate configuration, CA bundle readability, and credential separation offline without sending network traffic or printing secrets:

```bash
python -m commercial.admin check-smtp-config /etc/commerce/private.json
```

When `credentials_file` is used, `SmtpNoticeTransport` and `SmtpVerificationSender` reload credentials on send so rotated relay passwords take effect without restarting the service. Reusing `Settings.secret` as the SMTP password is rejected. Missing or unreadable credential files fail closed with `transient_failed` (`smtp_credentials_unavailable`) without losing awards or blocking counter checkout.

## 3. Maturity Labels and Live Egress Gate

| Maturity | Allowed Network Target | Meaning |
| --- | --- | --- |
| `implemented` | None (all sends refused) | Adapter code present, not certified for testing |
| `locally_tested` (default) | Loopback only (`127.0.0.1`, `::1`, `localhost`) | Verified against local TLS SMTP harness; external relays refused (`live_egress_not_certified`) |
| `provider_tested` | Configured sandbox or provider relay | Verified by the operator against a real provider sandbox |
| `live_enabled` | Configured production SMTP relay | Explicitly authorized by the business owner after legal and provider checks |

Independent policy controls in `reward_dispatch_policy` (`rehearsal=true`, `paused=true`, `email_enabled=false`, and `rehearsal_customers` allowlist) remain enforced on top of the adapter maturity gate. If `SmtpNoticeTransport.send()` ever receives a `DispatchMessage` with `rehearsal=true`, it refuses to connect (`rehearsal_guard`).

## 4. Accessible Content and Privacy Boundaries

- **Neutral reward notices**: Every reward email includes a UTF-8 `text/plain` part and a semantic, high-contrast `text/html` alternative (`<!DOCTYPE html>`, explicit `lang`, escaped text). Copy follows the lock-screen-safe template without award names, monetary values, redemption proofs, peer rankings, internal IDs, or tracking.
- **Zero tracking**: Generated HTML contains zero `<img>` elements, zero scripts, zero external stylesheets/fonts, and zero tracking parameters. Portal links appear only when `Settings.portal_origin` passes strict public HTTPS origin validation (never `localhost`, RFC 1918 IPs, or `.local` hosts).
- **OTP verification emails**: Generated strictly on authenticated `contact_verify_request` submissions from the customer portal. Contain only the 6-digit single-use code and expiry duration, with no login or prize redemption capability and no external links.
- **Data transferred to external relay**: When live delivery is enabled by the business, the external SMTP provider receives the sender identity, recipient email address, neutral subject/body (or 6-digit email verification code), and an opaque `Message-ID` correlation token (`<rn.<ref>@<sender_domain>>`). No phone numbers, photos, sales history, or redemption proofs leave the local host.

## 5. Exact SMTP Outcome and Bounce Mapping

| SMTP Phase / Reply | Mapped `TransportOutcome` | Retry / Fallback / Suppression |
| --- | --- | --- |
| `DATA` final `2xx` (e.g., `250 OK`) | `provider_accepted` (never `delivery_confirmed`) | Complete for SMTP; `reconcile()` returns `None` because plain SMTP has no outbound status polling |
| Connect/TLS/AUTH/EHLO/MAIL/RCPT timeout, network drop, TLS cert failure, `535` auth error, `4xx` | `transient_failed` | Retried with jittered exponential backoff; never suppresses the customer |
| `RCPT TO` `5xx` (e.g., `550 5.1.1`) | `permanent_rejected` | Authorized fallback queued under `preferred_with_fallback`; encrypted `provider_hard_bounce` recorded only when `trust_smtp_hard_bounce=true` and error is an unambiguous permanent mailbox failure (`5.1.1`, `5.1.2`, `5.1.3`, `5.1.6`, or `550`/`551`/`553` without conflicting enhanced code) |
| `RCPT TO` `552` (quota) or `554` (policy) | `permanent_rejected` | Never triggers `hard_bounce` suppression unless enhanced code is `5.1.1`/`5.1.2`/`5.1.3`/`5.1.6` |
| Timeout, disconnect, or SSL failure after `354` (`DATA` body transmitted) | `unknown_outcome` (`smtp_data_response_lost`) | Never blind-retried and never blind-fallback; awaits manual owner reconciliation |

For asynchronous RFC 3464 bounce reports received by an operator's trusted bounce mailbox (without opening any inbound port on the private installation), `parse_dsn_bounce()` and `apply_trusted_dsn_bounce_in_tx()` validate `multipart/report; report-type=delivery-status`, require `Action: failed` with permanent `5.x.x` status, correlate strictly via the opaque `<rn.<ref>@...>` token, ignore temporary `4.x.x` delays, and apply the transition through `reward_notices.apply_provider_status_in_tx()`.

## 6. Operational Costs and Offline Resilience

- **Potential external costs**: Outbound email relay volume fees (if using a commercial transactional SMTP provider), dedicated sending domain DNS configuration (SPF, DKIM, DMARC maintained by the business domain administrator), and bounce mailbox storage.
- **Offline resilience**: If internet connectivity or the SMTP relay is down, checkout (`sales.Counter._sale`), local portal inbox creation (`reward_portal_notice`), award inspection, and counter delivery remain completely unaffected. Pending email dispatches back off safely within bounded retry limits and never block POS transactions.
