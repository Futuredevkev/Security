# Rewards, Private Contact, and Recovery Operations Guide

Integration validation branch: `codex/reward-recovery-validation` (local validation integration branch combining stacked branches `01` through `11` on top of baseline `codex/product-quality` at `bb2031cf8d9fe9dfe16775750bd7bf560f6842d9`; never merged back onto `codex/product-quality`).
Schema version: **20** (`001_foundation.sql` through `020_push_subscriptions.sql`).

> [!IMPORTANT]
> **Rehearsal and certification status**: Passing local automated tests, contract harnesses, and browser E2E checks proves **implemented** and **locally_tested** status only. External messaging adapters are **not** certified against live third-party providers (`provider_tested`) and are **not** enabled for live operations (`live_enabled`). Do not process real customer data until local legal review, customer privacy notices, provider sandbox testing, key custody drills, and explicit owner sign-off are completed.

## 1. Channel Maturity Matrix and Pending External Decisions

Every delivery path tracks four explicit stages (`implemented`, `locally_tested`, `provider_tested`, `live_enabled`). Local tests never promote an adapter beyond `locally_tested`.

| Channel | Current Maturity | Transport & Dependencies | Connectivity Required | Data Leaving Local Host (When Live) | Pending Before Live Operations |
| --- | --- | --- | --- | --- | --- |
| Local portal inbox (`portal`) | `locally_tested` (local ready for pilot review) | Local SQLite + portal origin (`018_reward_notices.sql`) | Local LAN/HTTPS only (offline capable) | None | Site privacy notice & pilot sign-off |
| 24h in-person voucher (`issue_voucher`) | `locally_tested` (local ready for pilot review) | Local SQLite SHA-256 hash (`019_award_vouchers.sql`) | None (100% offline counter flow) | None | Staff counter-verification SOP |
| Email (`email`) | `locally_tested` (`provider_tested`: pending, `live_enabled`: off) | Python stdlib `smtplib` over SMTPS (465) or STARTTLS (587), TLS 1.2+ | Outbound TCP 465/587 to chosen SMTP relay | Sender identity, recipient email, neutral notice or 6-digit OTP, opaque `Message-ID` | Choose SMTP relay, configure SPF/DKIM/DMARC, test sandbox, set `maturity="provider_tested"` -> `"live_enabled"` |
| SMS (`sms`) | `locally_tested` (`provider_tested`: pending, `live_enabled`: off) | Python stdlib HTTPS TLS 1.2+ (`twilio_v2010` or `generic_https`) | Outbound HTTPS 443 to chosen SMS gateway | Recipient E.164 phone, sender ID/number, neutral 1-2 segment text or 6-digit OTP | Choose SMS carrier/vendor, budget per-segment fee (`estimated_segment_cost_minor`), confirm two-way `STOP`, test sandbox |
| WhatsApp (`whatsapp`) | `locally_tested` (`provider_tested`: pending, `live_enabled`: off) | Python stdlib HTTPS TLS 1.2+ to official Meta Graph Cloud API (`v23.0`) | Outbound HTTPS 443 to `graph.facebook.com` | Phone Number ID, recipient phone digits, approved template name/locale, neutral org name (optional public portal URL or 6-digit OTP) | Provision Meta WABA, register Phone Number ID, obtain Meta `APPROVED` templates, generate System User token, test sandbox |
| Web Push (`push`) | `locally_tested` (`provider_tested`: pending, `live_enabled`: off) | RFC 8291 (`aes128gcm`) + RFC 8292 (VAPID ES256) + RFC 8030 via installed `cryptography` | Outbound HTTPS 443 to allowlisted browser push services (FCM, Autopush, Apple, WNS) + public HTTPS portal origin | Encrypted neutral lock-screen payload, VAPID `sub` URI and public key | Generate host VAPID keypair, deploy portal over trusted HTTPS, verify real target browsers (Chromium/Firefox/Safari), set `maturity="provider_tested"` -> `"live_enabled"` |

No new third-party dependencies were added for external channels. Runtime additions since `bb2031cf8` are strictly pinned in `commercial/requirements.txt`: `cryptography==51.0.1` (AES-256-GCM, HKDF-SHA256, RFC 8291/8292 Web Push) and `pillow==13.0.0` (private photo validation, EXIF/GPS stripping, Lanczos resize, WebP re-encoding).

## 2. Local Integration Graph (Branches 01 through 12)

| Order | Branch | Parent | Commit SHA | Scope |
| --- | --- | --- | --- | --- |
| Base | `codex/product-quality` | upstream base | `bb2031cf8d9fe9dfe16775750bd7bf560f6842d9` | Intact pre-rewards baseline (schema 14) |
| 01 | `codex/rewards-flow-review` | `codex/product-quality` | `4246b53f2fd3d1095933e6e85b0d045c881e06dd` | Design doc, threat model, baseline characterization tests |
| 02 | `codex/customer-private-profile` | `01` | `8223b1c955516801a8fdbadc9c9c7bb62054af18` | Schema 15 encrypted private profiles, RBAC, keyring CLI |
| 03 | `codex/customer-private-photo` | `02` | `2972358b40c9f9b5d1db6d84be6deb8506a7f9db` | Schema 16 voluntary photo sanitization, EXIF stripping, encrypted blobs |
| 04 | `codex/customer-contact-preferences` | `03` | `2dc71f9b8476e761abb7fb1fda8897b2bb1c3b2f` | Schema 17 OTP verification, versioned consents, encrypted suppressions |
| 05 | `codex/reward-notice-lifecycle` | `04` | `b0516dd97911aff9872dc2cac336b131d834555f` | Schema 18 portal inbox, zero-PII outbox, supervised optional dispatcher |
| 06 | `codex/reward-contact-ui` | `05` | `047adc3d4006ad60449fcc998c3fe7fb5337cf60` | Owner-only reward contact drawer, on-demand private profile panel, E2E |
| 07 | `codex/reward-member-experience` | `06` | `00b9cd209a968f5723676df3433c95cad3257a6c` | Schema 19 member portal reward inbox, QR modal, 24h in-person vouchers |
| 08 | `codex/reward-email` | `05` | `57052294de0feb5078f5a158944a3d301833aa84` | Stdlib SMTPS/STARTTLS adapter, email OTP sender, DSN parser |
| 09 | `codex/reward-sms` | `05` | `3ef21091443ba587daf89b9d1d21232b764cd2d8` | Stdlib HTTPS TLS SMS adapter (`twilio_v2010` / `generic_https`), segment limits |
| 10 | `codex/reward-whatsapp` | `05` | `36115e814b6bb0613b32d22761aeafa37037721b` | Official Meta WhatsApp Cloud API adapter, template validation, webhook verification |
| 11 | `codex/reward-push` | `07` | `3047acc59552d384aa6bcc1cbbd7988ba1de5c46` | Schema 20 RFC 8291/8292/8030 Web Push adapter, encrypted devices, `/sw.js` |
| 12 | `codex/reward-recovery-validation` | `11` + local merges `08`, `09`, `10` | HEAD of this branch | Unified `MultiChannelVerificationSender`, 4-channel wiring, 16-case suite, benchmarks, packaging fix, and this guide |

Local merge commits inside `codex/reward-recovery-validation` preserve the full DAG (`8e8bfed37` email, `f9cd58502` sms, `ed7c40cca` whatsapp). Never force-push or merge this validation branch directly onto `codex/product-quality` without explicit owner authorization.

## 3. Verified Server-Side Access Control Matrix

Every read, write, thumbnail fetch, export, queue lookup, and event query enforces actor identity, organization, branch, and purpose on the server (`Cache-Control: no-store` on all sensitive endpoints):

| Actor | Verified Allowed Scope | Verified Denied Scope |
| --- | --- | --- |
| Authenticated titular (portal session + `Auth.recheck` for mutations) | Own private profile, voluntary photo, destination verification, channel/purpose consents, self opt-out, Web Push devices, portal reward inbox, award QR proof, own `private_export` | Any other titular's photo, profile, notice, or award (`403`/`404`); cross-branch access; setting `promotional` consent; using a revoked/logged-out cookie (`401`) |
| Organization `owner` (scoped to org + branch) | Campaign management, on-demand private summary, explicit audited `reveal` / `log_copy`, audited thumbnail view, notice policy/queue/detail/metrics, manual approve/dispatch/cancel/resolve_unknown/resend, manual contact log, assisted upsert/photo (with explicit customer authorization evidence), 24h in-person voucher issue/revoke/deliver | Other organizations/installations (`403`/`404`), non-owned branches (`404`), marking a destination verified, fabricating customer consent, lifting provider suppressions, bypassing `restore_frozen` |
| Branch `manager` | Branch campaign review (alias, award state, voucher status only), award delivery with valid proof or 24h voucher, 24h voucher issue/revoke after in-person verification, claim resolution | Private profile summary/reveal (`403`), private photo download (`403`), reward notice policy/queue/dispatch (`403`), campaign approve/close/issue/correct |
| Ordinary `admin`, `cashier`, `seller`, employee-who-is-also-customer (staff session) | Pre-existing POS, orders, inventory, or basic customer duties only | Private profiles (`403`), private photos (`403`), reward notices (`403`), campaign endpoints (`403`); employee's staff session cannot read their own customer private profile |
| Internal outbox dispatcher (`RewardDispatcher`) | Decrypts only the current verified destination needed for an authorized, unexpired, non-suppressed dispatch outside SQLite locks | Interactive UI access, photos, unverified destinations, opted-out channels, or sends during `paused`/`restore_frozen` |
| Insights reports, generic exports, Staff AI (`/sales/ask`), MQTT, cameras, Frigate NVR | Aggregate operational metrics only | Zero access to private profiles, photos, contact destinations, push endpoints, or secrets (verified by synthetic sentinel leak audit in `test_reward_recovery_validation.py::test_15_*`) |

## 4. Per-Installation Configuration and Secret Custody

Keep all secret files outside `store.db`, outside `private_photos_dir`, outside `commercial/web/`, and outside Git with `0600` host permissions (`Settings.boundaries()` rejects violations at startup). Empty example templates live in `commercial/deployment/*.example.json`.

### 4.1 Offline Console Commands (`commercial.admin`)

Run on a trusted local console with the commercial service stopped for keyring/photo maintenance (credential file updates for SMTP, SMS, WhatsApp, and Push reload per send without restart):

```bash
# 1. Initialize and rotate private profile / photo / verification / push keyring
python -m commercial.admin init-private-keyring /etc/commerce/private-keyring.json --key-id k1
python -m commercial.admin add-private-key /etc/commerce/private-keyring.json k2 --activate
python -m commercial.admin rotate-private-keys /var/lib/commerce/store.db /etc/commerce/private-keyring.json --photos-dir /var/lib/commerce/private-photos
python -m commercial.admin retire-private-key /etc/commerce/private-keyring.json /var/lib/commerce/store.db k1
python -m commercial.admin prune-private-photos /var/lib/commerce/store.db /var/lib/commerce/private-photos

# 2. Optional channel credentials (prompts privately on console, never prints secrets)
python -m commercial.admin set-smtp-credentials /etc/commerce/smtp-credentials.json smtp-user --credential-id c1
python -m commercial.admin check-smtp-config /etc/commerce/private.json

python -m commercial.admin set-sms-credentials /etc/commerce/sms-credentials.json --credential-id c1 --with-webhook-secret
python -m commercial.admin check-sms-config /etc/commerce/private.json

python -m commercial.admin set-whatsapp-credentials /etc/commerce/whatsapp-credentials.json --credential-id c1 --with-app-secret
python -m commercial.admin check-whatsapp-config /etc/commerce/private.json

python -m commercial.admin init-push-vapid-keys /etc/commerce/push-vapid-credentials.json --credential-id v1
python -m commercial.admin check-push-config /etc/commerce/private.json
```

### 4.2 Safe Default Switches and Cost Guardrails

- **Host switch**: `Settings.reward_dispatcher` defaults to `false`. When `false`, the UI reports manual-only dispatch and never pretends a browser timer is automatic.
- **Organization policy (`reward_dispatch_policy`)**: Starts with `dispatcher_enabled=false`, `paused=true`, `rehearsal=true`, and all four external channels (`email_enabled`, `sms_enabled`, `whatsapp_enabled`, `push_enabled`) set to `false`.
- **Rehearsal mode**: Leave `rehearsal=true` with synthetic `rehearsal_customers` until all local drills succeed. Every live transport enforces a secondary `rehearsal_guard` refusing any `DispatchMessage` with `rehearsal=true`.
- **Anti-fatigue and cost limits**: Default `per_customer_daily_cap=3`, `per_org_hourly_cap=60`, `reconnect_ramp_per_tick=5` (prevents reconnect bursts), quiet hours `22:00` to `08:00` local store time (`quiet_expiry_policy="suppress_if_expired"`), and SMS caps `max_segments=2`, `max_chars=320`.
- **Delivery strategy per campaign**: Default `preferred_with_fallback` sends to the customer's preferred authorized channel and falls back only on conclusive `permanent_rejected` (or all push devices returning `404`/`410`). Opt-in `all_authorized_channels` sends across all individually verified and consented channels with strict per-channel deduplication and cap enforcement.

## 5. Diagnostics, Ambiguous Outcomes, Opt-Outs, and Offline Contingency

- **Health and queue diagnostics**: Owners inspect `POST /api/v1/rewards/notices/read` (`action="metrics"`, `"queue"`, `"detail"`). Metrics aggregate non-PII counts by state, dispatch latency, queue oldest age, transient/permanent failures, suppressions, duplicates avoided, and worker running status.
- **Honest status semantics**:
  - `provider_accepted`: Accepted by SMTP (`250`), SMS API (`201`/`200`), Meta Cloud API (`wamid`), or Push Service (`201`). **Not** equivalent to handset delivery or prize pickup.
  - `delivery_confirmed`: Recorded only upon a verified provider confirmation signal (polling or signed webhook).
  - `unknown_outcome`: Recorded when a network drop/timeout occurs **after** transmitting the request body or when a crashed worker lease expires mid-send. The system **never** blind-retries and **never** blind-falls back on `unknown_outcome`.
  - **Resolving `unknown_outcome`**: Run outbound reconciliation (`reconcile_unknown_dispatches`, supported on SMS `twilio_v2010`/`generic_https`) or verify in the provider dashboard and submit `action="resolve_unknown"` (`confirmed_external` or `cancel_no_resend`). Only if confirmed unsent should an owner use intentional `action="resend"` (capped at 2 resends with 300 s cooldown, explicit reason, and fresh eligibility re-check).
- **Opt-outs and suppressions**:
  - Customers can opt out per channel or globally from the portal even while the store is frozen or the encryption key is temporarily absent. Opt-out cancels pending external dispatches immediately but **never** annuls a valid award.
  - Carrier `STOP`, Meta error `131050`, SMTP `5.1.1`/`5.7.x` hard bounces (when `trust_smtp_hard_bounce=true`), and spam complaints create encrypted organization-level suppressions (`customer_contact_suppression`) that staff cannot bypass.
- **Offline, missing-key, and disk-full contingency**:
  - **Internet outage**: Counter sales (`sales/write`), local portal inbox viewing, and counter prize delivery (via wallet proof or 24h in-person voucher) keep working without delay. Outbound notices back off with jittered exponential backoff outside SQLite locks; redeeming a prize in person cancels pending outbound notices automatically.
  - **Missing encryption key**: Private profile reads/writes and external dispatch fail closed (`503 encryption_key_unavailable`) without corrupting data, degrading permissions, or blocking checkout and local prize redemption.
  - **Low disk space (`< min_free_mb`)**: Middleware rejects writes with `503 unavailable` while still permitting `/api/v1/logout`, preventing partial writes or silent prize loss.

## 6. Upgrade, Backup, Restore, and Rollback Procedure

### 6.1 Clean Install and Upgrade from Schema 14 (`bb2031cf8`) to Schema 20

1. Stop the commercial staff and portal services (`systemctl stop commercial`).
2. Take an offline validated backup of `store.db` before touching binaries:
   ```bash
   python -m commercial.db backup /var/lib/commerce/store.db /secure/backups/pre-upgrade-s14.db
   ```
3. Back up `/etc/commerce/private.json`, keyring files, and `private_photos_dir` separately (never place secrets or customer data inside distributable release archives).
4. Deploy the verified commercial ZIP artifact and locked Python runtime (`pip install --no-index --find-links $WHEELS -r commercial/requirements.txt && pip check`). Keep staff (`origin`) and customer (`portal_origin`) on distinct HTTPS hostnames.
5. Run startup migrations (`Database.migrate()` executes idempotently; running twice leaves schema at the current `user_version`, 22 as of [staff notices](staff-notices.md), with zero retroactive notices or inferred consents for pre-migration awards).

### 6.2 Backup Comparison and Post-Restore Recovery Gate

Never overwrite the live database in place and never auto-resend messages after a restore:

1. Quiesce all writers and compare candidate backups without disclosing row data:
   ```bash
   python -m commercial.db compare /secure/backups/cut1.db /var/lib/commerce/store.db
   # Exit 0 = identical, 2 = differences (table names and counts only), 1 = invalid
   ```
2. Restore to a **new isolated file path**:
   ```bash
   python -m commercial.db restore /secure/backups/cut1.db /var/lib/commerce/store-restored.db
   ```
   `restore` automatically revokes all sessions, activates `sales_freeze`, rotates available award proofs, revokes all active 24h in-person vouchers (`revoked_reason='restore'`), revokes all active Web Push subscriptions (`revalidation_required=1`), flags private profiles/photos/verifications/consents with `revalidation_required=1`, sets `reward_dispatch_policy` to `dispatcher_enabled=0, paused=1, restore_frozen=1`, converts in-flight `sending` dispatches to `unknown_outcome`, and moves `queued`/`transient_failed` dispatches back to `pending_review`.
3. Reconcile independent post-snapshot register receipts, refunds, prize deliveries, and customer/carrier opt-outs externally before reactivating intake.
4. Execute the enforced 4-step unfreeze sequence as the organization owner:
   - `POST /api/v1/sales/read` (`action="reconcile"`) -> confirm `mismatches == 0`.
   - `POST /api/v1/sales/write` (`action="resume"`) -> clears `sales_freeze`.
   - `POST /api/v1/rewards/notices/write` (`action="reconcile_restore"`, `confirmed=true`) -> clears `restore_frozen` while keeping `paused=true`.
   - Record any post-snapshot opt-outs (`contact_record_opt_out` / `contact_record_provider_suppression`) and cancel already-delivered notices before toggling `paused=false`.

### 6.3 Rollback Options

- **Feature-flag rollback (same schema, preserves all new data)**: Stop services, set `reward_dispatcher=false`, `private_profiles=false`, and `smtp`/`sms`/`whatsapp`/`push` to `null` in `private.json`, and restart. All sales, loyalty, campaigns, and local portal awards continue operating normally without deleting encrypted tables.
- **Full binary downgrade to schema 14 (`bb2031cf8`)**: Because `commercial.db._version()` fails closed when `user_version (20) > len(_MIGRATIONS) (14)`, a schema-14 binary intentionally refuses opening a schema-20 store. To downgrade binaries, restore the pre-upgrade schema-14 backup (`pre-upgrade-s14.db`) to an isolated path and reconcile subsequent receipts independently (verified in `commercial/deployment/rehearse.py`).

## 7. Verification Evidence, Benchmarks, and Packaging Record

### 7.1 Mandatory 16-Case Matrix (`commercial/tests/test_reward_recovery_validation.py`)

All 16 mandatory acceptance cases ran cleanly (**12/12 tests OK** in `27.280 s`) with two isolated installations, two branches, all staff/member roles, 6+ participants, a walk-in customer without a phone or portal account, an employee who is also a customer, synthetic privacy sentinels, and controlled clocks (`America/Montevideo`):

| Cases | Test Method | Verified Outcome |
| --- | --- | --- |
| 01, 02 | `test_01_02_voluntary_board_divergence_and_minimum_cohort_drop` | A leads 5-member voluntary board; F withdraws (5 -> 4) hiding board with zero alias leak; B wins privately without board identity exposure; B gets portal + external notice, A gets zero promises |
| 03 | `test_03_multichannel_integration_otp_routing_and_full_delivery` | Unified `MultiChannelVerificationSender` routes email/sms/whatsapp OTPs strictly; `api.create_app` wires all 4 adapters; `all_authorized_channels` sends 4 distinct channels with zero duplicates; redemption emits 1 receipt and blocks later reminders |
| 04, 05 | `test_04_05_non_award_cases_and_pre_migration_historical_awards` | Progress-only edition, tied shortage, simulations/reviews, and unissued `earned` awards emit 0 notices; pre-migration schema-14 award upgraded twice to schema 20 stays consultable with 0 retroactive notices or inferred consents |
| 06, 11 | `test_06_11_walkin_without_phone_24h_voucher_and_concurrent_terminals` | Walk-in customer with no phone/photo/portal account gets manual follow-up + SHA-256-hashed 24h voucher + revoke/reissue; two concurrent manager terminals race to strictly 1 delivery (`200`) and 1 refusal (`409`); winning key replays identical receipt; expired voucher rejected (`409`) |
| 07 | `test_07_cross_installation_branch_role_employee_customer_and_revoked_session_isolation` | Server denies Titular B, manager, ordinary admin, cashier, seller, employee-customer staff session, cross-branch owner, cross-installation owner2, and logged-out cookie (`401`/`403`/`404`) with `no-store` |
| 08, 12 | `test_08_12_phone_change_opt_out_erasure_refund_correction_claim_and_expiry` | Phone change, self opt-out (award survives!), profile clear, pre-close refund, post-close refund + owner `correct`, and award expiry cancel pending dispatches with 0 stale sends and intact audit history |
| 09 | `test_09_cross_process_shared_db_idempotency_orders_and_dispatch_lease` | Two independent app instances sharing one SQLite file preserve purchase idempotency, competing mobile order claim exclusivity, single logical notice, and single concurrent dispatch lease |
| 10 | `test_10_provider_faults_rate_limit_fallback_unknown_reconcile_and_callbacks` | 429 retry without blocking POS, permanent rejection ordered fallback (WhatsApp -> SMS), zero blind retry/fallback on `unknown_outcome`, outbound `reconcile`, idempotent duplicate callbacks, and out-of-order callback monotonicity |
| 13 | `test_13_restore_before_delivery_and_opt_out_freezes_and_reconciles` | `compare` detects post-cut delivery and opt-out; `restore` enforces `sales_freeze`, `restore_frozen=1`, `paused=1`, push/voucher/session revocation, 0 automatic sends, and the 4-step unfreeze gate |
| 14 | `test_14_photo_corrupt_oversized_exif_gps_replace_delete_and_orphan_prune` | Rejects corrupt JPEG (`422`), SVG (`415`), oversized payload (`413`); strips EXIF/GPS & orientation sentinels; atomic replace invalidates old `photo_id`; delete + `prune_photo_orphans` clean files |
| 15 | `test_15_sentinel_privacy_audit_reports_ai_logs_errors_sqlite_and_backups` | Synthetic sentinels (greeting, given/family name, phone, email, EXIF, push endpoint) verified absent from insights reports/exports, Staff AI `/sales/ask`, campaign review, error bodies, `commercial.*` logs, outbox/audit tables, AND raw `store.db`/`backup.db` bytes; present only in authorized export & reveal |
| 16 | `test_16_degraded_modes_missing_key_uninstalled_channel_expired_cred_disk_full_and_key_rotation` | Missing key fails closed (`503`) without harming POS/portal; uninstalled channel & expired creds fail boundedly; low disk returns `503` while allowing logout; full `k1 -> k2` rotation + `k1` retirement across all 5 encrypted tables + rotated `photo_id` verified |

### 7.2 Before (`bb2031cf8`) vs After (`codex/reward-recovery-validation`) Latency Comparison

Measured on the same Windows host (CPython `3.11.18`, Node `24.16.0`, isolated interpreter per mode and revision) running `commercial.tests.order_load.measure(True, mixed=False|True)` at 100, 1,000, and 10,000 synthetic profiles (100 samples per operation per point, zero errors). Reference targets from [campaigns.md](campaigns.md) and [release-validation.md](release-validation.md): checkout/queue p95/p99 below `250 / 1000 ms`, ranking below `1000 / 2000 ms`, review below `750 / 1500 ms`.

| Mode | Profiles | Operation | Baseline `bb2031cf8` p50 / p95 / p99 (ms) | Integrated Candidate p50 / p95 / p99 (ms) | Notes (Degradations Reported Explicitly) |
| --- | ---: | --- | --- | --- | --- |
| Paired | 100 | `overview` | 15.71 / 23.66 / 26.64 | 16.62 / 23.69 / 40.52 | +13.88 ms p99 tail, well under ceiling |
| Paired | 100 | `purchase` | 14.76 / 21.26 / 24.90 | 20.66 / 29.39 / 31.26 | +8.13 ms p95, 8.5x under 250 ms budget |
| Paired | 100 | `list` | 9.56 / 14.53 / 17.90 | 10.31 / 16.74 / 17.62 | +2.21 ms p95 |
| Paired | 100 | `ranking` | 23.39 / 29.39 / 30.47 | 25.49 / 31.70 / 67.37 | +36.90 ms p99 outlier, 29x under 2000 ms budget |
| Paired | 100 | `review` | 23.62 / 27.40 / 37.12 | 26.02 / 31.73 / 33.66 | +4.33 ms p95 |
| Paired | 1,000 | `overview` | 17.16 / 22.26 / 66.44 | 16.75 / 22.90 / 190.51 | Single Windows scheduling p99 spike (+124 ms); p50/p95 flat |
| Paired | 1,000 | `purchase` | 15.91 / 25.06 / 27.91 | 17.71 / 29.21 / 42.14 | +4.15 ms p95, +14.23 ms p99 |
| Paired | 1,000 | `list` | 10.28 / 15.42 / 16.67 | 9.57 / 14.68 / 16.69 | Parity |
| Paired | 1,000 | `ranking` | 27.26 / 34.56 / 36.22 | 29.08 / 41.14 / 50.80 | +6.58 ms p95 |
| Paired | 1,000 | `review` | 30.86 / 37.05 / 57.24 | 31.42 / 36.07 / 60.95 | Parity |
| Paired | 10,000 | `overview` | 16.21 / 21.42 / 31.17 | 17.02 / 22.15 / 38.21 | Parity |
| Paired | 10,000 | `purchase` | 15.52 / 26.32 / 46.66 | 17.57 / 26.48 / 31.90 | Parity (+0.16 ms p95) |
| Paired | 10,000 | `list` | 9.52 / 15.49 / 17.29 | 9.58 / 16.15 / 17.53 | Parity |
| Paired | 10,000 | `ranking` | 50.25 / 62.70 / 64.52 | 56.80 / 64.47 / 66.28 | +1.77 ms p95 |
| Paired | 10,000 | `review` | 95.34 / 131.07 / 170.38 | 90.77 / 119.83 / 130.77 | 786,762 B response; HTTP/decode/reencode 72.02 / 3.62 / 6.53 ms |
| Mixed | 100 | `purchase` | 22.23 / 37.60 / 74.88 | 24.60 / 44.47 / 94.79 | +6.87 ms p95, +19.91 ms p99 |
| Mixed | 100 | `list` | 21.45 / 29.79 / 43.53 | 18.69 / 24.33 / 26.15 | Within noise |
| Mixed | 100 | `ranking` | 35.46 / 57.95 / 84.28 | 34.02 / 62.45 / 106.24 | +4.50 ms p95, +21.96 ms p99 |
| Mixed | 100 | `review` | 30.45 / 48.97 / 56.50 | 30.33 / 48.25 / 57.52 | Parity |
| Mixed | 1,000 | `purchase` | 25.82 / 36.17 / 39.90 | 23.59 / 38.64 / 49.88 | +2.47 ms p95 |
| Mixed | 1,000 | `list` | 19.15 / 29.95 / 46.17 | 18.08 / 27.48 / 31.89 | Within noise |
| Mixed | 1,000 | `ranking` | 37.81 / 59.96 / 72.20 | 35.00 / 57.10 / 64.39 | Within noise |
| Mixed | 1,000 | `review` | 39.33 / 66.43 / 82.01 | 36.77 / 60.01 / 82.01 | Within noise |
| Mixed | 10,000 | `purchase` | 28.70 / 93.59 / 197.45 | 24.76 / 51.57 / 83.38 | Zero checkout regression |
| Mixed | 10,000 | `list` | 20.61 / 41.39 / 58.75 | 18.76 / 32.41 / 36.32 | Zero queue regression |
| Mixed | 10,000 | `ranking` | 46.14 / 113.55 / 132.02 | 68.72 / 114.59 / 148.47 | +1.04 ms p95, +16.45 ms p99 |
| Mixed | 10,000 | `review` | 95.18 / 163.76 / 212.57 | 115.96 / 168.95 / 212.41 | +5.19 ms p95; HTTP/decode/reencode 84.75 / 3.34 / 47.38 ms |

All 27 paired and mixed points passed every `campaigns.md` and `release-validation.md` gate with zero request failures. Minor localized tail increases (such as `100` paired `purchase` +8.13 ms p95 and `1,000` paired `overview` single p99 spike) are reported transparently; do not claim an overall throughput speedup from single-host synthetic runs.

### 7.3 Dedicated Reward Outbox, Query Plan, and Photo Memory Budget (`commercial/tests/reward_load.py`)

Distinct from the order-queue budget in `campaigns.md`, the reward notice outbox operates under its own justified local budget designed to keep SQLite write locks brief and prevent external network latency from ever affecting counter sales:

| Dimension | Declared Budget | Observed Synthetic Result |
| --- | --- | --- |
| Hot query plans (`EXPLAIN QUERY PLAN`) | 100% index search (`SEARCH ... USING INDEX`), 0 table scans | 6/6 pure index scans (`reward_dispatch_due`, `reward_notice_branch`, covering `reward_portal_unread`, `customer_private_profile` PK, `push_sub_customer`, `campaign_award_voucher_award`) |
| `campaign review` (50 awards) | 0 `customer_private_profile` reads, 0 `customer_private_photo` reads (no per-row N+1) | 33 total SQL statements, **0** private profile reads, **0** private photo reads |
| `notice queue` page (25 items) | 0 `customer_private_profile` reads, 0 `customer_private_photo` reads | 9 total SQL statements, **0** private profile reads, **0** private photo reads |
| On-demand single private profile summary | <= 25 SQL statements, 1 profile read, 1 photo metadata read | 17 total SQL statements, **1** profile read, **1** photo metadata read |
| Photo upload sanitization + AES-256-GCM (20x 1200x900 EXIF-GPS JPEG) | p95 <= 500 ms, `tracemalloc` peak <= 16 MiB | p50 `130.45 ms`, p95 `176.18 ms`, p99 `273.89 ms`, peak **`1.44 MiB`** |
| Outbox 200-notice backlog drain (batches of 25, 4 ms transport I/O outside lock) | <= 1000 ms/batch tick; concurrent POS p95/p99 still < `250 / 1000 ms` | 200/200 drained in 8 ticks: batch p50/p95/p99 `158.92 / 174.03 / 176.06 ms`; concurrent POS (50 purchases) p50/p95/p99 **`14.77 / 30.41 / 33.39 ms`** |
| Crash/restart lease recovery (50 stale leases) | <= 250 ms | **`19.48 ms`** (50/50 recovered cleanly) |
| Attempt retention pruning (200 historical rows) | <= 250 ms | **`9.18 ms`** (200/200 pruned cleanly) |

### 7.4 Packaging Rehearsal and Packaging Defect Fixed

During live rehearsal of `commercial/deployment/package.py` against freshly built Vite bundles (`npm run build` from clean LF `git archive HEAD` staging so Windows CRLF checkouts under root `web/` do not trigger false input mismatches):

- **Defect caught and fixed**: `commercial/web/portal/dist/assets/index-*.js` registers the root Service Worker `"/sw.js"`, which matched `_check_assets()`'s asset regex and failed with `ValueError: Missing entry or lazy asset` when looking for `portal/dist/assets/sw.js`. Fixed `_check_assets()` in `commercial/deployment/package.py` to accept `"sw.js"` strictly for `commercial/web/portal/dist` when the integrity-verified root `portal/dist/sw.js` exists, while continuing to reject `"sw.js"` inside `assets/` or inside staff `commercial/web/dist`, backed by a new regression test in `commercial/tests/test_package.py`.
- **Deterministic archive verification**:
  - Build 1 & Build 2 SHA-256 (identical byte for byte): `796921b9af58e0519c8c5f7283e73fb5b854f25be556f2f628dd7406725f693a` (staging from `ed7c40cca`; re-verify SHA after final branch 12 commit).
  - `python -m zipfile -t` passed; isolated extraction imported `commercial.api`, `commercial.portal`, and `local_ai` with zero Frigate modules loaded.
  - `commercial/deployment/rehearse.py` passed both against **schema 14 (`bb2031cf8`)** (`2/2 OK` in `2.533 s`, verifying 14 -> 20 double migration, schema-14 rejection of schema-20 DB, pre-upgrade rollback recovery, dual origins, `/sw.js` headers, and 1,441,792-byte backup/restore in `0.047 s` / `0.047 s`) and against **same-schema 20** (`2/2 OK` in `1.821 s`, backup/restore `0.063 s` / `0.062 s`).

### 7.5 Full Serial Suite Verification Summary

- `python -u -m unittest discover -s commercial/tests`: **279/279 OK** in `424.638 s` (zero failures, zero skips; includes all 4 external channel adapter suites, DAG import acyclicity check `OrderArchitecture.test_standalone`, `test_package` regression, `test_db` migrations 1..20, and all 16 mandatory acceptance cases in `test_reward_recovery_validation.py`).
- Embedded scale checks observed during full serial run: branch scope ramps `1/4/16` mean `8.49 / 7.81 / 9.17 ms`; campaign scope ramps `1/4/16` mean `9.51 / 10.68 / 9.80 ms`; queue ramps `1/16/256/1024` `0.20 / 0.56 / 8.10 / 25.68 ms`; Staff AI 40-question bank p50/p95/p99 `24.51 / 29.72 / 32.45 ms`.
- Static analysis: `ruff check commercial` (`0`), `ruff format --check commercial` (`0`, 112 files), `mypy --strict --follow-imports=silent commercial` (`0`, 112 source files), `git diff --check` (`0`), em-dash audit (`0`).
- Frontend (`commercial/web`): `npm run i18n:check` (`0`), `npm run lint` (`eslint` + `prettier --check`, `0`), `npm run build` (`tsc --noEmit` + staff `dist` + portal `portal/dist` with `/sw.js`, `0`), and `npm run e2e` (**84/84 passed** in `3.2 m` across `desktop`, `tablet`, `mobile` for `admin.spec.ts` and `portal.spec.ts`).
