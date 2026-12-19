# Phase 6 | Voluntary synthetic assistance

This local exercise tests a one-to-one workflow with random integers and
deliberately constructed errors. It has no camera, image input, biometric
model, gallery, identity search or external service. A positive result
has no authority. No legal or independent technical clearance exists for
real capture, field trials or release. See the [privacy gates](privacy.md).

## Operator exercise

Use an isolated synthetic database and synthetic users only. Follow the
[foundation runbook](foundation.md) for private settings and backup.
Upgrade staff and portal together. Migration 010 runs on staff startup
even when the option is off. Keep one staff process per database.
For this exercise enable both customers and synthetic_assistance in staff
settings and restart. The latter defaults to false. No dependency changes.

1. In Customers, register a test alias using the normal registration
   notice. Visit consent is independent. Keep the fixed QR card private.
   Scanning and ordinary service work without opening the simulation,
   even after a refusal, inconclusive result or withdrawal. Continue to
   use the regular portal workflow for rotating QR codes.
2. A branch manager scans the fixed card, checks the alias, opens
   Synthetic 1:1 assistance and reads the optional simulation notice.
   For a separate affirmative choice only, check the consent box and
   enroll. Scan again to refresh the profile version.
3. A manager or a cashier with a register in that branch chooses one
   scenario and obtains a fresh voluntary decision for each attempt.
   The simulation compares against this one cardholder's test fixture.
   A result never confirms a visit, creates a payment, issues a proof,
   credits points or approves a redemption. Follow the usual independent
   checks even on a match. On any error use the ordinary QR workflow.
   Close the preview with Cancel. It also clears after 60 seconds.
4. To withdraw without needing the card, a manager or owner verifies
   the request, searches the branch directory, checks the profile ID
   and chooses Withdraw consent and delete test template. Refresh history.
   A withdrawal can be recorded even after automatic cleanup. To correct
   a mistaken enrollment, withdraw first and collect a new decision.
   The owner can export consent history. Administrators cannot run the
   exercise or read these individual decisions.

## Contract, retention and recovery

POST /api/v1/assistance with the staff cookie, Origin, X-CSRF-Token,
UUID Idempotency-Key and JSON containing action, branch_id, id and current
customer version. See [strict inputs](../../commercial/assistance.py).
Unknown fields and numeric consent are rejected. No sample is accepted.

| Action | Additional fields | Effect |
| --- | --- | --- |
| simulate_enroll | code, notice equal to simulation-v1, consent true | Create one random 16-bit fixture and record the grant |
| simulate_check | code, voluntary true, scenario and register_id for cashiers | Return only a simulated outcome |
| simulate_remove | None | Delete the fixture and record withdrawal |

Enroll and remove advance the profile version. A changed payload with
the same actor and key conflicts. Retry an uncertain command unchanged
while the receipt exists. A repeat returns only repeat, never a previous
match. After reload, review history and scan again. Comparison attempts
may be consumed if a response is lost. The UI does not persist retry keys.
Transactions include authorization, per-actor signed request fingerprint,
empty retry result, mutation and branch audit. Audit records the actor,
time, branch and simulated outcome without the profile ID, QR or fixture.
Grant and withdrawal decisions live in erasable customer history. Standard
command cleanup applies. Protect audit and backups against inference from
timestamps. Rejected validation requests do not create business events.

A template is usable for 900 seconds from server enrollment and at most
10 checks including missing probes. Attempt ten deletes it. Expired rows
are unusable and cleaned in batches of up to 32 per committed new request
in that organization and branch. Idle branches can retain expired rows.
Keep the server clock trustworthy. A changed QR digest, closure or portal
deletion request invalidates the template. Profile erasure cascades.
Disable the option and restart staff to clear all remaining fixtures.
The history of decisions remains until profile erasure. A restart with
the option enabled preserves any still-valid enrollment.

Backups can contain fixtures. Protect and retire copies under the approved
retention procedure. Logical deletion cannot guarantee physical erasure
from SQLite pages, journals or older copies. Use the supported restore
command to a new private path. It deletes all templates, invalidates
sessions, deactivates profiles and freezes sales. Never open a raw copy
as a recovered live database. Reconcile grants, withdrawals, deletion
requests and economic records independently. Keep unverifiable copies
isolated. To roll back, stop commercial processes and restore matching
pre-upgrade code, both bundles and a consistent schema 009 backup with
the matching tools. Preserve the upgraded copy for reconciliation.

## Local evidence and limits

The comparison counts differing bits with a tolerance of two. The
scenario determines the disturbance, so these cases test decision handling
and cannot estimate biometric performance.

| Fixture relationship | Changed bits | Expected and observed |
| --- | --- | --- |
| Same, clear | 0 | Match |
| Same, noise | 2 | Match |
| Same, occluded | 3 | False rejection |
| Other | 16 | Different |
| Similar impostor | 1 | False acceptance |
| Missing probe | None | Inconclusive |

The scripted set forces one false rejection in three genuine cases and
one false acceptance in two impostor cases. The missing probe is excluded
from both denominators. These ratios are properties of the test design.
No evidence exists for real accuracy, bias, liveness or spoof resistance.

Use the [local commands](phase-02.md#reproduction) with existing locked
dependencies. Target commercial.tests.test_assistance and
commercial.tests.test_sales.Sales.test_synthetic_match_cannot_authorize_redemption
for isolated HTTP checks. Use the production bundles and in-process bridge
only. Filter Playwright with -g "voluntary synthetic" for the manager flow.

On Windows, Intel Core i7-6500U, Python 3.11.9, one in-process ASGI client
used the Assistance fixture with one manager, branch and synthetic card.
After one warmup enrollment and ten clear checks, repeat ten times with
a fresh enrollment, incrementing version and ten sequential clear checks.
Each cycle ended with zero live templates. All 100 checks matched.
Nearest-rank check latency including HTTP test assertions was 39.38 ms
p50, 66.85 ms p95 and 125.49 ms p99. Including reenrollments and row
counts, the measured loop took 5.13 seconds and 3.69 process CPU seconds.
Python allocation tracing started after warmup and peaked at 175,262 bytes.
WAL file length went from 646,872 to 4,144,752 bytes. Other local test
suites were running. This single run excludes RSS and native allocations.
It gives no sustained throughput guarantee or NVR coexistence evidence.

Four threads submitted eight identical enrollments and sixteen distinct
checks. One grant committed, ten matched and six were unavailable. The
existing 8 KiB request ceiling, disk reserve and writer deadline apply.
No inference worker or queue is added. Audit growth and contention still
need operational budgets. The suite injects disk refusal and an audit
write failure, tests branch cleanup and tenant denial, expires a live
template, restores a snapshot and exercises disabled startup. With a
funded synthetic account, match text and the card alone both failed to
redeem. The balance stayed at two until independent proof was supplied.

## Review and reproduction notes

Local regression passed 110 commercial unittest cases and 51 Chromium
scenarios across desktop, tablet and mobile with the production bundles
and in-process bridges. Dependency checks, Ruff lint and format, strict
mypy, locale parity, ESLint, Prettier, TypeScript and both builds passed.
The final same-application refinement to the redemption test also passed
separately. The synthetic workload measured 66.85 ms p95 over 100 checks.

An early run overlapped an edit to the migration index. Schema validation
rejected a temporary database during an Insights test. The unchanged
validator and the affected test passed with the final migration. Run
against a stable source tree. Never edit an applied migration on a
deployed database. Use fresh disposable fixtures for this exercise.

Independent read-only review confirmed corrections to scoped expiry,
tenth-check deletion, disabled startup, fixed QR guidance, restricted
history and withdrawal wording. The redemption test also passed after
moving the supervisor and cashier into one enabled application.
The review covered local code only. The legal and technical gates for
any real capture or trial are still open. No NVR or security alert tests
were run in this phase.
