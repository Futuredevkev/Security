# Phase 8 | Synthetic Team

## Setup and operator guide

Use only isolated test accounts and synthetic transactions. Follow the
[foundation](foundation.md) and [sales](sales.md) backup and upgrade
procedures. Staff migration 009 runs even with Team off. Update the portal
to the matching schema before opening the copy. Set both sales and team to
true in private staff settings and restart for this exercise. Team defaults
off. Use separate named cashier, branch manager and owner credentials. Never
recycle an account for another person. A random shift badge identifies one
assignment and grants no access. Only staff authentication grants access.
Administrators cannot open Team. Disable team and restart to suspend it.

1. Open a cashier shift. In Sales and loyalty, select the register and Team.
   The branch manager refreshes goals, verifies the cashier ID and checks
   remaining opportunity, breaks, comparable roles and accommodations.
   Use 1 to 12 whole productive hours times 1 to 5 comparable tickets per
   hour. Skip unsuitable shifts. These are fixture limits, without empirical
   calibration. One immutable offer per shift prevents moving the target.
2. The cashier checks the hours and total, then accepts or declines. Ignore
   an unsuitable offer or decline without penalty. For an error, leave it
   unused and agree on a new goal in another shift. No automatic credit.
   Copy the purchase operation ID from register history and claim it before
   closing. Only the same cashier's manual purchases in this shift after
   acceptance qualify. Imports, duplicates and returned sales are excluded.
   The sequence cutoff avoids clock ambiguity. Up to 100 claims per goal.
3. Refresh after closing or posting a return. Each claimed purchase with
   zero refunded amount contributes one ticket. Any partial or full refund
   or void removes that ticket. Compare IDs against sales history and run
   branch reconciliation. A freeze blocks Team. One symbolic star is earned
   at or above target after closing. Results can change with later returns.
   No money, rankings, customer fields, cameras or disciplinary actions.
4. Open evidence to see the timeline. After closing, the cashier may appeal
   an accepted goal once for unequal opportunity, missing credit or returns.
   Pending review suspends the star. The independent owner checks the
   evidence, then confirms the calculation or awards an exception star.
   The exception survives later returns. Decisions preserve the underlying
   sales and claims. Escalate subsequent disputes outside this simulation.
   Never use this limited workflow to decide employment matters.

## Contract and recovery

POST JSON to /api/v1/team/read or /api/v1/team/write with the existing
staff session, matching Origin, CSRF header, branch_id and register_id.
Read returns five newest assignments per page. Pass next as before.
Cashiers see only their own history even when another cashier is active.
Managers see their branch and owners select within their organization.
Writes require a UUID Idempotency-Key, shift and action. See commercial/team.py
for bounded fields. Repeat an uncertain request with the same body and key.
The UI keeps retry keys in memory only. Refresh history after reload before
retrying. State transitions and unique sale IDs prevent duplicate credit.
A changed payload with the same actor and key conflicts. Grant checks,
event recording and audit share one writer transaction. The general audit
shows access and changes by register. The restricted event log retains
actor, action, timestamp, reason codes and evidence. Protect it and backups
against indirect identification. No automatic purge or historical score
snapshots. Each read computes current results from up to 104 events per goal.

Updating a worker account revokes outstanding goals on open shifts. Restore
to a new private path using the foundation procedure. Sessions are invalidated,
sales freeze and open goals are revoked. Reconcile receipts, returns, grants,
appeals and later decisions with independent records before resuming. Keep
unverifiable copies isolated. Preserve the upgraded database separately.
Rollback requires matching pre-upgrade data, backend and both web bundles.

## Evidence and remaining gates

Local Windows synthetic validation passed 97 commercial unittest cases.
The updated Team case passed separately with restore revocation and event
preservation. It covers disabled access, invalid scope, peer isolation,
role separation, duplicate and changed retries, rate bounds, acceptance
cutoff, duplicate claims, close, partial return, appeal and final decision.
A temporary schema 008 database preserved its organization after two migrate
calls, reached 009 with empty goals and passed foreign_key_check.
Ruff check and format, strict mypy, locale parity, ESLint, Prettier,
TypeScript and both production builds passed. Chromium desktop, tablet and
mobile tested owner empty history and refresh through the local bridge.
The full multi-role workflow was tested through HTTP, not browser automation.
Independent read-only review identified stale shift access, audit disclosure
and ambiguous translations. A second pass verified the corrections.

Require independent labor, privacy, retention, compensation and fairness
review before real personnel use. Assess pressure to split tickets, uneven
opportunities, account reuse, reviewer independence, accessibility and
later appeals. No field evidence, pilot permission or production approval.
