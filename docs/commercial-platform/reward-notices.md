# Reward Notice Lifecycle, Portal Inbox, and Supervised Local Outbox

Status: **Implemented and locally tested** (Branch `05`, `codex/reward-notice-lifecycle`; external adapters added in Branches `08` through `11`: [reward-email.md](reward-email.md), [reward-sms.md](reward-sms.md), [reward-whatsapp.md](reward-whatsapp.md), [reward-push.md](reward-push.md)).
Not yet enabled for live operations: production activation requires local legal review, explicit host opt-in (`Settings.reward_dispatcher=true`), provider credentials, and owner unpause.

## 1. Authoritative Business Transition

Reward availability, local portal inbox delivery, optional external dispatch, and physical redemption are strictly independent state machines:

- **Single authoritative trigger**: `commercial.reward_notices.on_award_available_in_tx()` runs exclusively inside the same SQLite transaction where `campaign_award.state` transitions to `available` (`commercial/campaigns.py` `_reserve` on `close` when `rules.manual=false`, or `_apply` on owner `issue` when `rules.manual=true`).
- **Zero spurious triggers**: Simulations, `review` reads, failed closes, stock/budget shortages, tied blocks skipped for shortage, provisional alias boards, `earned` (unissued) awards, and historical pre-migration `campaign_award` rows never create notices or infer consent.
- **Persistent local portal inbox**: Whenever the winner has an active `portal_account` (and has not explicitly opted out of `portal` `award_available` notices), `reward_portal_notice` is created atomically in the same transaction, even when `private_profiles=false` or when the host has no internet access.
- **Zero PII in outbox tables**: `reward_portal_notice`, `reward_notice`, `reward_notice_dispatch`, `reward_notice_attempt`, `reward_notice_event`, `reward_dispatch_policy`, and `reward_manual_contact` never store phone numbers, email addresses, photos, redemption proofs (`campaign_award.proof`), rendered message bodies, or raw provider responses.
- **Idempotency key**: Logical notices are uniquely keyed by `(installation_id, subject_key, purpose, occurrence)`. Channel fallback, retries, and process restarts never create a second logical `reward_notice`. Per-channel dispatch rows are uniquely keyed by `(notice_id, channel)` with a deterministic `idempotency_key` preserved across retries and backup/restore.

## 2. State Machine

```mermaid
stateDiagram-v2
    [*] --> portal_only : local_only or no eligible external channel
    [*] --> pending_review : notice_mode=manual with eligible channel
    [*] --> queued : notice_mode=automatic with enabled eligible channel
    portal_only --> queued : owner approve after channel configured
    pending_review --> queued : owner approve
    pending_review --> cancelled : redeem / correct / opt_out / change / owner cancel
    queued --> sending : atomic lease claim (<=25 batch, short lock)
    queued --> cancelled : redeem / correct / opt_out / change / owner cancel
    queued --> suppressed : eligibility gate blocked at claim time
    queued --> expired : award expired before dispatch
    sending --> provider_accepted : transport accepted (rehearsal or provider 2xx)
    sending --> delivery_confirmed : synchronous confirmation
    sending --> transient_failed : timeout/429/5xx/offline (jittered backoff)
    sending --> permanent_rejected : invalid destination / hard bounce / stop
    sending --> unknown_outcome : ambiguous response or crashed lease recovery
    transient_failed --> queued : backoff elapsed and attempts < max
    transient_failed --> expired : retry budget or award expired
    transient_failed --> cancelled : redeem / correct / opt_out / change
    provider_accepted --> delivery_confirmed : verified callback / outbound poll
    provider_accepted --> permanent_rejected : verified late bounce
    permanent_rejected --> queued : authorized fallback channel (preferred_with_fallback)
    unknown_outcome --> delivery_confirmed : reconciled or owner confirmed_external
    unknown_outcome --> cancelled : owner cancel_no_resend
```

Manual contact logged by an owner (`reward_manual_contact`: `in_person`, `phone_call`, `external_app`) is recorded independently and never mutates provider delivery status or `campaign_award.state`. Logging `phone_call` or `external_app` requires `external_data_exit_acknowledged=true`.

## 3. Campaign Options and Delivery Strategies

`commercial/campaign_rules.py` extends `Rules` with backward-compatible optional defaults:

- `notice_mode`: `"local_only"`, `"manual"` (default), or `"automatic"`.
- `delivery_strategy`:
  - `"preferred_with_fallback"` (default): selects the customer's preferred eligible external channel first (otherwise ordered `whatsapp`, `push`, `sms`, `email`), falling back to the next authorized enabled channel only when the previous one certainly delivered nothing: a conclusive `permanent_rejected` outcome, an exhausted retry budget, or a channel the owner turned off. Never falls back on `unknown_outcome`, while retries remain, or on customer opt-out.
  - `"all_authorized_channels"` (opt-in): queues one deduplicated dispatch per individually verified and consented external channel enabled by the organization, bounded by per-customer daily caps, per-organization hourly caps, quiet hours, and immediate cancellation upon redemption or revocation.

## 4. Optional Supervised Local Dispatcher

`commercial/reward_dispatcher.py` follows the bounded thread lifecycle of `commercial/sales_verification.py`:

- **Host opt-in**: starts only when `Settings.sales=true`, `Settings.customers=true`, and `Settings.reward_dispatcher=true` (defaults to `false`). Without it, the installation runs strictly in manual/local mode (`automatic_dispatch_available=false`), and the owner can still trigger explicit single-notice manual dispatch (`dispatch_now`).
- **Paused and rehearsal by default**: `reward_dispatch_policy` defaults to `dispatcher_enabled=0`, `paused=1`, `rehearsal=1`, and all external channels disabled (`0`). In rehearsal mode, only customers listed in `rehearsal_customers` (verified org-scoped synthetic IDs) can be dispatched through the built-in local `RehearsalTransport` with zero external network traffic.
- **Short-lock 3-phase execution**:
  1. Phase A (short write transaction): recover expired leases to `unknown_outcome`, revalidate award state/expiry/hold/freeze, rehearsal allowlist, quiet hours (`quiet_expiry_policy`), rate caps, and `contact_preferences.channel_eligibility()`, decrypt destination in memory only, render lock-screen-safe neutral copy (never including `localhost`, RFC1918 IPs, `.local` URLs, proofs, or peer data), and claim up to `min(25, reconnect_ramp_per_tick)` rows with a 60 s lease.
  2. Phase B (zero SQLite lock held): invoke the registered `NoticeTransport` (or `RehearsalTransport` when `rehearsal=true`).
  3. Phase C (short write transaction): persist sanitized `reward_notice_attempt` metrics, apply exponential jittered backoff, record provider suppressions when reported on live hard bounces/STOPs, enqueue authorized fallback if applicable, and recompute parent `reward_notice.state`.
- **Zero checkout impact**: `sales.Counter._sale` executes zero notice queries or writes, and `campaigns.review` reads notice status via a single indexed SQL join without decrypting private profiles.

## 5. Authorization, Endpoints, and Recovery

| Surface | Allowed Actor | Capabilities |
| --- | --- | --- |
| `POST /api/v1/rewards/notices/read` | Organization `owner` (verified branch) | `policy`, `queue`, `detail`, `metrics` (sanitized non-PII; `manager`, `admin`, `cashier`, `seller`, cross-branch/org receive `403`) |
| `POST /api/v1/rewards/notices/write` | Organization `owner` (verified branch + `Idempotency-Key`) | `configure_policy`, `reconcile_restore`, `approve`, `dispatch_now`, `cancel`, `resolve_unknown`, `resend` (max 2, 300 s cooldown, explicit reason + confirm), `schedule_reminder` (opt-in only), `log_manual_contact`, `prune_attempts` |
| `POST /api/v1/sales/campaigns` (`review`) | `owner` vs `manager` | `owner` sees `alias`, `customer_id`, `has_portal_account`, sanitized `notice` summary, `next_action`; `manager` sees minimal `id`, `slot`, `reward_id`, `state`, `expires`, `receipt`, `alias` only; neither receives `proof` or PII |
| Portal `POST /api/v1/account` | Authenticated titular (`__Host-customer` + CSRF) | `view` includes `unread_reward_notices`; `reward_notices_list` returns own inbox with live award status (`has_proof`, never raw proof in list); `reward_notice_read` marks read without consuming the award |

- **Backup restore freeze (`commercial/db.py`)**: `restore` automatically sets `reward_dispatch_policy` to `dispatcher_enabled=0, paused=1, restore_frozen=1`, converts any in-flight `sending` dispatches to `unknown_outcome`, moves `queued` and `transient_failed` dispatches back to `pending_review` (`restore_frozen`), and logs `restore_frozen` events. No restored snapshot can ever auto-resend messages; the owner must clear `sales_freeze`, explicitly run `reconcile_restore`, and re-enable dispatch while restored titular permissions still require re-verification and fresh consent.
- **Channel maturity labels**: API responses strictly distinguish `implemented`, `locally_tested`, `provider_tested`, and `live_enabled`. Passing local synthetic tests never advances external channel adapters to `provider_tested` or `live_enabled`. See [reward-push.md](reward-push.md) for the Web Push (RFC 8291/8292/8030) adapter contract, SSRF protections, and shared-device handling.
