# Rewards, Private Contact, and Operational Continuity Design

Baseline reference: `codex/product-quality` at `bb2031cf8d9fe9dfe16775750bd7bf560f6842d9`.
Status: **Design and baseline characterization only** (no private storage, photo upload, or external messaging active on this branch).
All examples and tests use synthetic data. Real-world operation requires local legal review, site privacy notices, and explicit deployment sign-off per [privacy.md](privacy.md).

## 1. Scope and Product Decisions

This program is installed per business on local infrastructure. It preserves private single-organization deployments, offline local operation, multi-branch scope, role permissions, backup/restore recovery, and full separation from Frigate NVR. Hosted SaaS, platform billing, online payments, general CRM, bulk marketing, and mandatory central services remain out of scope.

Approved product decisions for the upcoming stacked branches:

1. **Private profile readers (strict default)**: Only the authenticated customer (self-service in the customer portal) and an authorized organization **owner** (with verified organization and branch scope) can view private profile fields, photo thumbnails, and contact destinations. A **branch manager** retains existing campaign review, delivery validation, and claim resolution powers without seeing photos or contact destinations. Ordinary **admins**, **cashiers**, **sellers**, support tools, AI assistants, MQTT adapters, and Frigate cameras have zero access to private profiles or campaign contact data.
2. **Authoritative award transition**: Only a persistent transition of `campaign_award.state` to `available` (either on `close` when `rules.manual` is false, or on owner `issue` when `rules.manual` is true) authorizes a winner notice. Provisional board positions remain portal-only with explicit non-binding copy. Final non-winning positions are never promised prizes and are treated as a separate opt-in event type (disabled by default). Optional expiry reminders use an independent preference (disabled by default) and re-verify that the award is still `available` and unexpired.
3. **Delivery posture**:
   - Local portal inbox is always generated whenever the customer has a portal account, surfaced prominently at the top of the portal ("My awards" / inbox) as well as inside the campaign card.
   - Manual review before external dispatch is the default mode; automatic dispatch is opt-in per campaign (`local_only`, `manual`, `automatic`).
   - Channel strategy (`delivery_strategy`): **preferred channel with ordered fallback** (`preferred_with_fallback`) is the safe default, attempting the customer's preferred verified external channel first (for example WhatsApp, Push, SMS, or Email according to highest visibility and customer choice) and falling back to authorized alternatives only after a conclusive terminal failure. An opt-in **multi-channel strategy** (`all_authorized_channels`) may be selected per campaign only across channels the customer individually verified and consented to, enforcing strict per-channel deduplication (`(installation_id, award_id, purpose, occurrence, channel)`), per-person/per-organization fatigue caps, quiet hours, and immediate cancellation once the award is redeemed or superseded. Never broadcast to all channels by default.
   - Optional local dispatcher runs inside the commercial staff process using the bounded supervised worker pattern established by `commercial/sales_verification.py`, starting **paused by default** and in **rehearsal (dry-run) mode** until explicitly enabled by the owner.
4. **Metrics**: Retained posted purchases in `sales_entry` remain the default authority for campaign metrics (`spend`, `frequency`, `days`, `average`, `referrals`, `streak`). Camera detections never count as customer visits or scores.
5. **No-phone / no-portal redemption**: Customers without a phone or portal account remain first-class participants. After independent in-person verification, an authorized owner or branch manager can issue a one-time, revocable, short-lived (24-hour) physical campaign delivery proof bound strictly to that `campaign_award` and branch, without reusing purchase credentials or exposing codes in external messages.
6. **Data minimization, retention, and deletion**:
   - Existing `customer` table and `commercial/customer_inputs.py` remain strictly alias-and-language only.
   - Private profile data lives in an isolated encrypted extension linked by `(organization_id, branch_id, customer_id)`. Permitted optional fields: voluntary photo, display greeting name, optional first/last name, normalized E.164 phone (tested with `+598` without hardcoding a single country), independent WhatsApp flag, email address, optional time zone, and channel/purpose preferences (reusing `customer.language`).
   - Excluded fields: government IDs, street addresses, health data, full birth dates, free-form staff notes, and biometric templates.
   - Withdrawal, closure, or erasure immediately purges private contact fields and photo thumbnails and cancels pending outbox notices while retaining anonymous economic evidence (`sales_entry`, `campaign_award` accounting). Sanitized technical delivery attempt metadata defaults to 90-day configurable pruning. These are technical safety defaults, not legal retention advice.
7. **Maintained libraries for encryption and imaging**:
   - Branch `02` introduces `cryptography` (AES-256-GCM authenticated encryption + HKDF key derivation) in `commercial/requirements.in` / `.txt` rather than custom cryptography.
   - Branch `03` introduces `Pillow` (real image decoding, decompression bomb limits, EXIF orientation normalization, clean re-encoding stripping 100% of EXIF/GPS metadata).
   - SMTP email (`08`) uses Python standard library (`smtplib`, `ssl`, `email.message`).
   - Absence of encryption keys, photos, or internet connectivity must never block checkout, local award inspection, or authorized counter delivery.

## 2. Baseline End-to-End Trace (SHA `bb2031cf8`)

| Step | Actor | Action | Screen | Endpoint | Function | Table / Event | Permission | Observed Baseline | Existing Test | Gap | Minimum Change |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1. Enrollment | Staff / Customer | Create branch customer | `Customers.tsx` / `portal/Auth.tsx` | `POST /api/v1/customers/write`, portal `POST /api/v1/register` | `customers.Registry.write`, `portal_auth.Auth._register` | `customer`, `customer_event`, `portal_account`, `portal_event` | Branch staff or 10-min invite | Stores alias and language only; rejects unknown fields with 422 | `test_customers.py`, `test_portal.py` | No private contact extension or channel consent | Add isolated encrypted private profile tables and endpoints |
| 2. Loyalty join | Customer / Staff | Join program and set segmentation | `portal/Wallet.tsx`, `Member.tsx` | Portal `POST /api/v1/account`, `POST /api/v1/sales/write` | `loyalty.Loyalty.join`, `portal_service.Portal._preferences` | `loyalty_member`, `loyalty_link`, `loyalty_consent` | Authenticated titular or staff | Creates branch link `(org, branch, customer_id) -> member_id` | `test_portal.py`, `test_loyalty.py` | No notice channel preferences, verification, or re-auth on sensitive profile edits | Add versioned consent log, destination verification, and password recheck |
| 3. Purchase | Cashier / Seller | Record identified sale | `Till.tsx`, `Orders.tsx` | `POST /api/v1/sales/write` (`purchase`) | `sales.Counter._sale`, `loyalty.Loyalty.purchase` | `sales_entry`, `sales_outbox`, `loyalty_purchase`, `sales_day`, `sales_cohort` | Open shift on assigned register | Atomic journal and verification outbox | `test_sales.py`, `test_orders.py` | None on checkout path | Keep checkout untouched (zero extra queries or network I/O) |
| 4. Standings | Customer | View progress and join alias board | `portal/Challenges.tsx` | Portal `POST /api/v1/account` (`view`, `participate`, `withdraw`) | `campaign_portal.decide`, `campaign_portal.wallet` | `campaign_alias`, `campaign_event` | Member with `segmentation=1` | Anonymous per-edition aliases, >=5 cohort, no scores or names | `test_campaigns.py::test_aliases` | UI does not distinguish voluntary board from private award ranking; shows reward slug | Add clear explanatory copy and friendly reward names |
| 5. Close / Issue | Owner | Close edition and issue awards | `Campaigns.tsx` | `POST /api/v1/sales/campaigns` (`close`, `issue`) | `campaigns._apply`, `campaigns._reserve` | `campaign`, `loyalty_inventory`, `campaign_award`, `campaign_event` | Owner only | Freezes snapshot, reserves stock, creates `earned` or `available` award with `proof` | `test_campaigns.py::test_portal_and_close` | Transition to `available` creates no portal notice or outbox intent | Enqueue local notice + idempotent outbox intent in same transaction |
| 6. Result review | Owner / Manager | Inspect winners and act | `Campaigns.tsx` | `POST /api/v1/sales/campaigns` (`review`) | `campaigns._review`, `campaigns._apply` | Reads `campaign`, `campaign_award`, `sales_entry` | Owner or branch manager (`admin` gets 403) | `awards` omits `member`/`customer_id`/alias; `plan` shows raw hex `member_id` | `test_campaigns.py::test_isolation`, `test_review_release` | Owner cannot identify winner, view photo/contact on demand, or act from result row | Actor-specific projection with alias + notice status; owner-only on-demand private drawer |
| 7. Notification | System / Owner | Notify winner of available award | None | None | None | None | N/A | Winner learns only by opening portal and scrolling to campaign card | None | No portal inbox, no outbox queue, no manual review queue, no external adapters | Add portal inbox + transactional outbox + supervised optional worker + thin channel adapters |
| 8. Redemption | Manager / Owner + Titular | Verify proof and deliver once | `Campaigns.tsx`, `portal/Challenges.tsx` | `POST /api/v1/sales/campaigns` (`deliver`) | `campaigns._apply` (`deliver`) | `campaign_award` (`redeemed`, `receipt`), `campaign_event` | Owner or branch manager | Atomic single delivery, concurrent second attempt returns 409 | `test_campaigns.py::test_portal_and_close` | No QR rendering for campaign proof in portal; no in-person proof for no-phone winners; `rights` export omits awards | Add private QR modal in portal + revocable 24h in-person award proof + extend `rights` export |
| 9. Refund / Restore | Owner / Operator | Handle late refunds, corrections, and restore | `Campaigns.tsx`, CLI `commercial.db` | `POST /api/v1/sales/campaigns` (`correct`), `commercial.db restore` | `campaigns._apply` (`correct`), `db.Database._copy` | `campaign_award` (`corrected`), `sales_freeze` | Owner / local operator | `correct` releases stock; `restore` rotates `proof`, clears aliases, sets `sales_freeze` | `test_campaigns.py`, `test_db.py` | No notice cancellation on correction/expiry/revocation; no outbox freeze on restore | Cancel obsolete intents on state/consent change; freeze dispatch on restore |

## 3. Component Reuse Inventory

| Capability | Existing Asset | Decision | Notes |
| --- | --- | --- | --- |
| Branch customer registry | `commercial/customers.py`, `003_customers.sql` | **Direct (preserve)** | Keep alias-and-language contract and `test_customers.py` guarantees intact |
| Loyalty membership and shared stock | `commercial/loyalty.py`, `004_loyalty.sql` | **Direct** | Reuse `loyalty_link`, `loyalty_inventory`, and `loyalty_hold` without creating a second points/stock system |
| Portal authentication and recheck | `commercial/portal_auth.py` (`Auth.recheck`, Argon2id, `__Host-customer`) | **Extend** | Reuse `Auth.recheck` for all sensitive private contact edits, photo deletion/replacement, exports, and opt-outs |
| Campaign scoring, allocation, and receipts | `commercial/campaign_rules.py`, `commercial/campaigns.py` | **Extend** | Reuse frozen snapshot, `campaign_award`, `deliver` receipt; add actor-scoped projections and notice creation on `available` |
| Supervised background outbox worker | `commercial/sales_verification.py` (`Verification`, `sales_outbox`) | **Adapt pattern** | Follow the same thread lifecycle (`Event`, `join(3)`, disk reserve check, exponential backoff, bounded SQLite batches) for the optional paused-by-default notice dispatcher |
| Staff audit and idempotency receipts | `commercial/store.py` (`Store.audit`, `Store.previous`, `Store.remember`) | **Direct** | Audit every private profile read, contact reveal, copy confirmation, manual contact log, and resend without logging PII or secrets |
| Modal dialogs and QR rendering | `commercial/web/src/Common.tsx` (`Modal`), `qrcode.react` (`QRCodeSVG`) | **Direct** | Reuse Radix Dialog accessibility and `208x208` level-M margin-4 QR pattern verified in `product-quality.md` |
| Security alerts channels | `frigate/security_alerts/channels.py` | **Avoid** | Strictly isolated to NVR cameras and security operators; zero imports from `frigate/` in `commercial/` |
| Staff AI assistant | `commercial/staff_chat.py`, `local_ai.py` | **Direct (keep isolated)** | Must never read private profile, photo, or contact tables |
| Packaging and backup/restore | `commercial/deployment/package.py`, `commercial/db.py` | **Extend** | Update `package.py` if subpackages are added; update `db.py` `restore` to freeze notice dispatch and handle private photo cleanup/revalidation |

## 4. Threat Model, Encryption, and Key Custody Design

This section must be satisfied before persisting any private contact data or photos (branches `02` and `03`).

### 4.1 Assets to Protect

1. Private contact fields (`greeting_name`, `given_name`, `family_name`, E.164 `phone`, `email`, `timezone`).
2. Voluntary profile thumbnails stored as encrypted files outside public web roots.
3. Verification codes / OTP hashes and channel provider credentials (SMTP password, SMS API key, WhatsApp token, VAPID private key).
4. Campaign award proofs (`campaign_award.proof` and physical single-use redemption codes).

### 4.2 Threats and Mitigations

| Threat | Mitigation |
| --- | --- |
| Cross-role or cross-tenant access (manager, admin, cashier, seller, another customer, another branch/org) | Enforce actor, role, organization, branch, and subject binding inside every backend transaction; fail closed (403/404); never send private fields to frontend to hide with CSS |
| Theft of SQLite database file or backup snapshot alone | Encrypt private profile blobs and private thumbnail files with AES-256-GCM using keys stored separately in private host configuration (outside `store.db` and outside version control). Bind Associated Authenticated Data (AAD) to `(organization_id, branch_id, customer_id, record_type, key_id)` to defeat row/file swapping |
| Missing or revoked encryption key | Fail closed on private profile reads/writes, photo serving, and external dispatch (return explicit safe error code) without deleting encrypted rows, breaking checkout, or blocking award delivery via proof |
| Saved thumbnail URL reused after logout, role revocation, or photo replacement | Serve thumbnails only via authenticated route with opaque random `photo_id`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`; rotate `photo_id` on every replace and delete old ciphertext file atomically |
| Malicious image uploads (SVG/HTML/polyglot, EXIF GPS leak, decompression bomb, disk fill) | Validate raw byte cap before decode, verify real image format via Pillow allowlist (`JPEG`, `PNG`, `WEBP`), enforce max pixel count (`MAX_IMAGE_PIXELS`) and dimensions, transpose EXIF orientation, re-encode cleanly to WebP/JPEG stripping all metadata, discard original, enforce per-branch/rate/disk-reserve limits |
| Phone/email enumeration or recycled phone takeover | Return neutral responses on verification requests; never disclose whether a contact belongs to another account; separate destination version from verification state; changing phone/email immediately invalidates prior verification and cancels pending notices to the old destination |
| Weak portal session reuse on shared device | Require fresh password (`Auth.recheck`) before editing/replacing contact destinations, deleting/replacing photos (where sensitive), exporting private data, or closing account; clear browser state on close/logout and on `BroadcastChannel` session change |
| Duplicate or stale outbound notifications (retry storm, late refund, consent revocation, DB restore) | Transactional outbox with unique logical business key `(installation_id, award_id, purpose, occurrence)`; re-check consent, destination version, award state, expiry, hold, and freeze before every attempt; freeze dispatch automatically on `db.py restore` until explicit owner reconciliation and resume |
| Leakage into logs, error payloads, reports, AI chat, browser history, or lock-screen notifications | Keep PII out of URLs, `audit`, `commands`, HTTP route logs, `sales_entry`, `staff_chat`, and `insights`; mask contacts by default in UI; scrub provider errors before persistence; use neutral lock-screen-safe external message copy |

### 4.3 Key Custody, Rotation, and Host-Operator Boundary

- **Key separation**: Store a dedicated `private_keyring` (`active_key_id` + map of `key_id -> 32-byte base64 key`) in the private deployment configuration file (or file-referenced secret outside the repo with `0600`/restricted ACL), distinct from `Settings.secret` (sessions/CSRF) and distinct from `store.db`.
- **Key derivation**: Derive per-purpose subkeys via HKDF-SHA256 (`info=b"commercial-private-profile-v1"` vs `b"commercial-private-photo-v1"`). Encrypt with AES-256-GCM and a fresh 96-bit CSPRNG nonce per write.
- **Rotation**: Adding a new key and switching `active_key_id` immediately encrypts all new writes with the new key while retaining read access to older `key_id` rows until an offline CLI re-encryption pass (`commercial.admin rotate-private-keys`) completes and retires the old key.
- **Documented boundary against host operator**: Because the local commercial process must decrypt destinations at send time and decrypt profiles for the owner, an attacker with full root/administrator access to the live host (both the running process memory and `private.json`) can access decrypted data. Encryption protects stored databases, backups, stolen disks, and logical separation, not against a compromised host administrator.

## 5. Authoritative Permission Matrix

| Actor | Private Profile & Photo | Contact Reveal / Copy | Campaign Results & Actions | Notice Dispatch & Review | Redemption & Receipt |
| --- | --- | --- | --- | --- | --- |
| Authenticated titular (own valid branch link) | Read/edit own profile, upload/replace/delete own photo, verify own contact, export/withdraw | Sees own data in portal (re-auth for sensitive changes) | Own progress, optional alias board (>=5), own awards, claim review | Sees own local portal notices, marks read, sets channel/purpose preferences | Sees private QR/proof for own `available` award, sees own receipt |
| Authorized owner (verified org + branch) | On-demand read of private profile and photo for permitted purpose; assisted edit only with recorded request/verification | Explicit audited reveal/copy action | Full campaign lifecycle (`list`, `restrict`, `draft`, `simulate`, `approve`, `pause`, `resume`, `review`, `close`, `issue`, `deliver`, `correct`, `resolve`) | Review queue, approve/send manual notices, log in-person contact, configure channels/campaign mode, pause/resume dispatcher | Deliver with proof, issue revocable 24h in-person proof, view receipt |
| Branch manager (assigned branch only) | **Denied (403)** | **Denied (403)** | `list`, minimal `review` (alias/prize/state, no photo/contact), `deliver`, `resolve` | **Denied (403)** (no external contact destination or send) | Validate proof and confirm single atomic delivery; issue in-person proof if authorized by policy without seeing private contact |
| Ordinary admin, cashier, seller, support | **Denied (403)** | **Denied (403)** | **Denied (403)** on campaigns (existing non-campaign duties unchanged) | **Denied (403)** | Existing checkout/points duties only |
| Other member or unauthenticated visitor | **Denied (401/403/404)** | **Denied** | Zero cross-member data | **Denied** | **Denied** |
| Internal dispatcher worker | No interactive access, no photo access | Decrypts only current verified destination during authorized send | Reads award validity/expiry/hold/freeze state only | Executes bounded outbox attempts and records sanitized outcomes | None |
| AI (`staff_chat`), Frigate NVR, cameras, MQTT, generic reports/exports | **Zero access** | **Zero access** | Aggregate budget/outcome summaries only (>=5 threshold) | **Zero access** | **Zero access** |

## 6. Award and Notice State Machines

Award availability, local portal notice, external dispatch, and physical redemption are independent state machines. An external delivery failure never revokes or hides an available award.

```mermaid
stateDiagram-v2
    state "Campaign Award (campaign_award)" as Award {
        [*] --> earned : close (manual=true)
        [*] --> available : close (manual=false)
        earned --> available : owner issue
        available --> redeemed : atomic deliver (valid proof -> receipt)
        earned --> corrected : owner correct (releases stock)
        available --> corrected : owner correct (releases stock)
        earned --> expired : now >= expires
        available --> expired : now >= expires
    }

    state "Logical Notice Intent (reward_notice)" as Notice {
        [*] --> portal_only : available (local_only or no verified external channel)
        [*] --> pending_review : available (mode=manual + eligible channel)
        [*] --> queued : available (mode=automatic + eligible channel)
        pending_review --> queued : owner approve/send
        pending_review --> cancelled : award redeemed/corrected/expired or consent revoked
        queued --> sending : atomic worker claim (lease)
        sending --> provider_accepted : provider accepted (2xx / SMTP 250)
        sending --> transient_failed : timeout / 429 / 5xx / offline
        sending --> permanent_rejected : invalid recipient / hard bounce / opt-out
        sending --> unknown_outcome : response lost after send (requires reconciliation)
        sending --> suppressed : revalidation failed (consent/hold/freeze/opt-out)
        transient_failed --> queued : backoff elapsed and attempts < max
        transient_failed --> expired : retry budget or award expired
        provider_accepted --> delivery_confirmed : verified delivery callback / query
        provider_accepted --> permanent_rejected : verified late bounce
        permanent_rejected --> queued : authorized fallback channel exists
        queued --> cancelled : award redeemed/corrected/expired or destination changed
        unknown_outcome --> delivery_confirmed : reconciliation confirmed
        unknown_outcome --> cancelled : owner resolved
    }
```

Manual contact by an authorized owner (for example, phone call or in-person follow-up) is recorded as an independent audited event (`manual_contact_logged`) with actor, timestamp, channel, outcome, and next step, never mutating provider delivery proof.

## 7. Performance and Contention Budgets

Inherited budgets from [campaigns.md](campaigns.md) and [release-validation.md](release-validation.md):

- Checkout (`purchase`), order queue (`list`), and till overview: **p95 < 250 ms**, **p99 < 1000 ms**, 0 errors.
- Campaign ranking/review: **p95 < 1000 ms**, **p99 < 2000 ms** (release-validation target < 750 / 1500 ms).
- Mandatory invariants for all new branches:
  1. **Zero new queries or writes on `sales.Counter._sale`** (checkout path).
  2. **Zero per-row private profile decryption or thumbnail loads** in `campaigns.review` list views (load private profile strictly on demand for one selected customer).
  3. **No network I/O inside any SQLite transaction or HTTP request on checkout**.
  4. **Dedicated dispatcher budget**: claim batch <= 25 intents per short transaction (< 50 ms writer lock hold), perform external I/O outside SQLite locks, apply per-recipient and per-organization rate limits, quiet hours, exponential backoff with jitter, and bounded reconnect ramp to prevent bursts after outages.

## 8. Branch Execution Plan and Maturity Labels

Every branch includes its own migrations (when applicable), server-side authorization tests, UI/i18n updates (when applicable), documentation, and verification record before advancing:

| Order | Branch | Deliverable |
| --- | --- | --- |
| 01 | `codex/rewards-flow-review` | This design/threat model, reuse inventory, and baseline characterization suite (`test_rewards_baseline.py`) |
| 02 | `codex/customer-private-profile` | Encrypted private profile persistence, keyring/AAD, owner/titular authorization, portal re-auth, erasure/export, restore handling |
| 03 | `codex/customer-private-photo` | Bounded upload route, Pillow decode/EXIF strip/re-encode, encrypted private storage, authenticated no-cache thumbnail route, atomic replace/delete |
| 04 | `codex/customer-contact-preferences` | E.164 phone/email normalization, single-use throttled verification, versioned consent per purpose/channel, opt-out and invalidation on change |
| 05 | `codex/reward-notice-lifecycle` | Portal inbox, transactional outbox on `available`, idempotency, state machine, paused-by-default supervised dispatcher, restore freeze, metrics |
| 06 | `codex/reward-contact-ui` | Fast results table with alias/prize/status, owner-only on-demand private drawer, audited reveal/copy, review queue, manual contact log |
| 07 | `codex/reward-member-experience` | Portal "My data", "How I receive notices", "My awards" with QR, clear provisional vs final copy, revocable 24h in-person proof for no-phone winners |
| 08 | `codex/reward-email` | Secure SMTP adapter (stdlib), rehearsal/allowlist mode, contract tests |
| 09 | `codex/reward-sms` | Configurable SMS adapter contract, segment/cost guards, opt-out handling, local contract tests |
| 10 | `codex/reward-whatsapp` | Official WhatsApp Business Cloud API adapter, template/language validation, status reconciliation, local contract tests |
| 11 | `codex/reward-push` | Explicit session-bound Web Push subscription, shared-device revocation, expired endpoint cleanup |
| 12 | `codex/reward-recovery-validation` | Full 16-case synthetic acceptance matrix, paired benchmarks, dual-origin Playwright E2E, backup/restore/rollback, packaging, operating guide |
| 13 | `codex/operational-flow-audit` | Cross-module audit report (customers/loyalty, team/incentives, orders/sales/returns, portal/chat/alerts/reports); approved fixes in separate branches |

Documentation and UI must strictly distinguish four maturity states for every channel and capability: **implemented**, **locally tested**, **provider tested**, and **enabled for live operations**. Passing local synthetic suites never removes rehearsal or legal-review gates.
