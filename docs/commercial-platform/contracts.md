# Domain and contract design

This document describes the target domain. See the [phase 1 runbook](foundation.md) for implemented endpoints and actual administrative guarantees. See [Sales](sales.md) for the implemented local economic commands and their limits. See [Insights](insights.md) for the phase 2 counting contract.

## Ownership

- Organization owns businesses, staff grants, employee records, customers, and loyalty programs. Business owns branches. Branch owns registers and installations. Installation scopes camera identifiers. Zone names belong to a camera and configuration revision.
- Operator is an authenticated principal. Employee is an employment relationship. A customer may enroll in multiple programs through distinct memberships. Consent records bind customer, purpose, notice version, decision, and effective time. Revocation takes effect independently by purpose.
- Purchases and items belong to a branch and register. A refund references its purchase. Membership owns point movements and the derived balance. Program owns versioned rules and rewards. Redemption links a membership and reward within that program. Scope campaigns explicitly by program and eligible branches.
- Preserve organization scope in unique keys and parent references. Use globally unique origin IDs across installations, even offline. Validate the full parent chain on reads, writes, exports, and asynchronous delivery. Keep separate files, cache keys, credentials, and backup namespaces. A shared database requires an independent isolation review and cross-tenant tests before adoption.

## Observations

Subscribe only to an authorized installation's configured MQTT prefix and events topic. The broker must limit the adapter to read access. A prefix may contain all cameras and identifiers. Do not grant access unless authorized for that entire source. Apply camera allowlists before projection.

Validate the observed before/after/type envelope. Project only a version, trusted scope, camera, track ID, label, frame time, false-positive flag, current zones, event type, receipt time, and mapping revision. Drop personal attributes, media, names, plates, and trajectories before downstream handling. Avoid retaining raw payloads in logs or failure queues.

Use one primary camera per entrance. Order stable A to B transitions as entries and B to A as exits. Require rearming before repeat crossings. Bound track state, deduplication, lateness, and expiry. Include source, track, direction, and crossing sequence in persisted crossing identity. Handle a repeated update differently from a genuine return. Quarantine ambiguous ordering, simultaneous zones, and tracking loss from confirmed counts. On restart or mapping change, invalidate incompatible state.

A detected outage marks an incomplete interval. Broker health does not prove completeness. Occupancy requires a verified anchor plus entries less exits and audited corrections. Surface drift and invalid values. Never infer unique customers from tracks. Keep estimated dwell separate from voluntary verified visits.

Aggregate by scoped access, interval, and revision. Apply late corrections to affected buckets only. Compare periods with equivalent coverage. Label purchases per estimated entry as an estimate, suppress invalid denominators, and disclose partial POS coverage. Define net revenue, refund treatment, currency, eligibility, and local business day before showing average ticket. Use consenting identified cohorts for retention where authorized.

## Economic commands

1. Authenticate and check effective scope. Validate input size, currency, program, and source. Use integer minor units and explicit decimal rounding. Store UTC instants, local business date, and branch time zone. Initial defaults are UYU and America/Montevideo.
2. In one transaction enforce uniqueness by organization, source, operation, and idempotency key. Persist a request fingerprint. Return the previous authorized result on identical retries. Reject conflicting content. Also enforce the provider's business key across imports and manual reconciliation.
3. Serialize competing debits and refunds using database guarantees. Reject overdrafts and excess refunds. Record purchase, rule version, eligible inputs, rounding, movements, balance projection, audit, and outbox atomically. Use validated declarative rules without user code. Never recalculate historical awards using new rules.
4. Confirm only after durable commit. Resolve timeouts through a status lookup. Compensate reversals with linked movements. Reconcile each projected balance to its ledger. Decide how to handle refunds after points have been spent before enabling redemption.
5. Dispatch after commit with stable IDs, bounded retries, and recipient deduplication. Escalate uncertain outcomes for reconciliation. Keep a durable inbox or equivalent uniqueness constraint for repeated deliveries. Never drop accepted economic work on saturation.

During a WAN outage the local register can record sales. Shared accruals remain pending until acknowledged by the program authority. No offline global spending without an approved reservation protocol. A local server outage must leave unconfirmed operations visibly unresolved.

## POS progression

Support observations alone, verified QR visits, manual entry, CSV/XLSX batches, reviewed receipt OCR, then authorized provider APIs or webhooks. Bound bytes, decompressed size, rows, batch size, processing time, and retention. Preview mappings and errors before import. Resume from committed batches and reconcile counts and totals. Require human review for uncertain OCR. Never equate amount and date alone with identity. Use synthetic fixtures until a real provider contract is available. Existing invoicing remains authoritative.
