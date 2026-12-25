# Customers | Staff guide and contract

This optional feature runs in the [commercial service](foundation.md) with its existing staff sessions, local SQLite database and private HTTPS origin. No Internet, NVR, broker, tracking data or POS is needed at the counter. A disconnected workstation cannot confirm an operation. There is no offline browser queue or cross-installation synchronization.

## Prepare an isolated trial

1. Use a disposable deployment with synthetic records. Review [privacy gates](privacy.md) before considering any real use. Take a protected pre-upgrade snapshot using the old release. Preserve the matching configuration, secrets, bundle and code.
2. Install from the locked dependencies and build the commercial web bundle as described in [validation](phase-03.md). Start only the separately authorized commercial process. Startup applies migration 003 even when Customers is off. Missing or false `customers` in private JSON hides the section and refuses customer operations. Set `"customers": true` at the top level and restart to enable it. Refresh staff sessions after configuration changes.
3. Provision an organization, business, branch and register. Sign in with individual staff accounts. Select Customers and choose the branch or assigned register. Each enrollment belongs to one organization and one branch. An alias is not unique. Never combine records by name. A second branch requires its own voluntary enrollment.
4. Keep the workstation private, disable input logging, browser password capture and saved form suggestions, restrict printing, and lock the screen when unattended. Apply the foundation connection, disk, body and upstream rate limits. Exclude request bodies, cookies, responses and exports from HTTP diagnostics.

| Staff role | Scope and operations |
| --- | --- |
| Cashier | Assigned branch and an existing register in that branch. Enroll, preview a presented credential and confirm a visit. No directory or history. Register selection identifies the workstation. It does not establish a cash shift. |
| Manager | Assigned branch. Counter actions plus search, history, correction, visit consent, credential replacement and revocation, and closure of active records. |
| Administrator | Same operations across the organization, one selected branch per request. |
| Owner | Administrator operations plus access to closed records, rights export and erasure. |

## At the counter

- Read the notice and obtain an affirmative registration decision. Use an alias and preferred language only. Record the customer's independent choice about visit history. Leave it unchecked if declined. Never enter contact, health, identity document or biometric data. The staff confirmation is an attestation, not a digital signature.
- Show the one-time QR to the customer for capture or print it privately. Close the card after handoff. It clears after two minutes. Do not photograph it on staff devices. Anyone with a copy can present it. A credential is a random 128-bit code encoded as 32 hexadecimal characters. It contains no URL or personal fields. Only a SHA-256 digest persists. Loss requires an authorized replacement after separate identity checks. Replacement invalidates the old card immediately.
- Use a keyboard-emulating QR reader and Enter, or type the code. Check presence and alias with the customer. The preview clears after one minute. Only confirm a visit with current permission. Possession cannot establish legal identity, authorize payment, grant rewards or sign in. No camera recognition is involved.
- A verified visit is one accepted, staff-confirmed presentation at that branch. The service rejects a second visit within 300 seconds, including across registers or after QR rotation. A backward clock jump can delay acceptance. Check host time before retrying. The rule can suppress legitimate quick returns. Counts measure confirmations, not distinct people or all entries. Last visit is the latest accepted server timestamp, absent until the first visit. Times are UTC epoch seconds displayed in the organization time zone.
- After a lost response, retry the identical form without leaving the screen. The receipt confirms the earlier effect without returning a secret. If the form was closed, check the directory and history first. Ask a manager to resolve uncertainty and issue a replacement. Never infer success from a timeout. Identical aliases can represent different people.

## Handle rights requests

Verify the requester and the correct branch record through an approved independent procedure. Do not rely on a QR or alias alone. Escalate ambiguous matches. Keep the request log separately protected and track deadlines. The built-in text needs a site-specific notice and legal review before real use.

1. Search by alias prefix. Check the full record reference and registration date. Review the profile and chronological evidence, newest first. Edit replaces the current alias and language without keeping prior values.
2. For access, the owner exports each history page privately as JSON. Follow Next until exhausted. Check that the profile version stayed constant across pages, otherwise restart. Explain codes and times in plain language. Deliver securely and delete working copies. Review separate administrative records where appropriate.
3. Withdraw visit permission to stop future confirmations while retaining the existing history. Revoking a credential leaves registration intact. Closing a registration withdraws both permissions and revokes the credential. Closure is final. Only the owner can review closed records.
4. For approved deletion, close first, then erase. This deletes the current profile, credential digest, consent records and visit timeline atomically. No per-person anonymized analytics are kept. The immutable branch audit retains staff activity, time, request ID and branch. Indirect correlation remains possible. Retry receipts keep random ID, version and keyed fingerprint for at least 24 hours with opportunistic cleanup. Erasure is logical. WAL, storage remnants, prior exports and snapshots require separate controls.
5. Establish retention periods, review closed profiles, erase expired records and rotate protected backups under an approved schedule. This release has no automatic age-based removal of customers or staff audit. Monitor file size and reserve space for WAL, copies and maintenance.

## API v1

Both endpoints use POST JSON under `/api/v1/customers/`, the staff cookie, matching Origin and X-CSRF-Token. Include `branch_id` and `action` in every body. Cashiers include `register_id` for counter operations. Reads also commit a branch audit. Requests therefore require writable storage. Use the [foundation error contract](foundation.md#api-and-limits). Invalid input returns 422, missing session 401, denied scope 403, absent or revoked credential 404, stale state or duplicate visit 409 and unavailable storage 503.

| Endpoint and action | Additional fields and result |
| --- | --- |
| read search | Optional prefix and cursor. NFC case-folded prefix with accent distinctions, sorted by normalized alias and ID. Up to 25 summaries with id, name, created and active. Use next as cursor. Restart after a concurrent rename or deletion. |
| read lookup | code. Returns id, name, version and visits only. |
| read history or export | id and optional before. Returns profile, up to 100 events and next as the next before value. Sequence is local to the subject. Export omits staff and register identifiers. |
| write enroll | name, language (en or es-UY), consent true and visits boolean. Records registry-v1 and visits-v1 decisions. |
| write visit | code, version from preview and confirmed true. |
| write edit or consent | id and version plus name and language for edit or visits boolean for consent. |
| write issue, revoke, close or erase | id and version. Issue rotates any current credential. Erase requires a closed record. |

Writes require a UUID Idempotency-Key. Retain it for the same command within the 24-hour retry window. A successful write returns id and version. Only the first response to enroll or issue includes code. A replay describes a historical result and does not prove the credential is still valid. New keys represent new intent. Grants and scope are checked before receipt lookup. Version checks, state, per-subject events, receipts and audit share one immediate transaction. Failed requests roll back. Route logs record status and latency without inputs.

## Disable, restore or roll back

Stop the commercial process before changing configuration. Remove the flag and restart to suspend access without deleting records. For a schema 3 restore use the [snapshot commands](foundation.md#recovery-and-disablement) with new protected paths. Restoration closes all active enrollments, clears their credentials and visit permission, increments versions and appends a restore event. It also invalidates sessions, occupancy and intake. Never directly serve a snapshot.

Keep recovery isolated. Verify staff grants and reconcile all post-snapshot withdrawals, corrections, exports and deletions against an independent protected rights log before reopening. Reapply erasures using the owner workflow in isolation. If reconciliation is impossible, keep the copy offline. Require fresh voluntary enrollment. A restore cannot reconstruct missing writes.

For rollback use the phase 2 code, bundle, configuration and its own pre-upgrade snapshot with the matching database tool. Preserve newer files separately and reconcile intervening work. The phase 2 executable rejects schema 3. Never edit user_version or drop tables to downgrade. No NVR rollback is required.
