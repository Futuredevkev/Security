# Synthetic staff periods

## Boundaries and installation

Use disposable accounts, orders and receipts in a private rehearsal only.
The labor, fairness, compensation, privacy and field approvals remain closed.
No funds move. No payroll export, employee monitoring, attendance inference,
identity matching, external messaging or camera access is provided.

Follow [foundation](foundation.md), [sales](sales.md), [Team](phase-08.md)
and [the order guide](implementation-sequence.md). Back up before migration.
Upgrade both offline bundles and the commercial service together. Apply the
existing database migrator through 013, including on installations that
keep Team off. Enable sales and team only on the synthetic staff origin.
No new runtime, dependency, license, package download, scheduled job or
Frigate change. The existing reserve and SQLite backup rules apply.

    Before
    Seller -> order -> shift holder -> purchase -> sales journal
    Customer program <- loyalty movements      -> order_event
    Cashier -> same manual shift -> Team claim -> historical star

    With staff periods
    Manager draft -> owner approval -> version and receipt cutoff
    Staff consent and declared spans -> independent validation
    Journal + latest credit + period evidence -> private estimate
    Appeal -> independent decision -> source correction -> new estimate
    Close -> immutable statement -> reconcile -> optional simulated receipt
    Late change -> comparison -> independent adjustment -> reconcile
    Staff points -> reserve -> approve -> deliver or release

The historical Team star still loses a ticket on any refund and requires
the original cashier's manual shift. It never consumes a new staff point.
A seller may have no register. Staff and customer balances, stocks,
budgets, credentials and claims are independent. No changes to the security
question -> authorized tool -> answer or example -> model evaluation ->
rollback paths. No shared model session. Extend the existing NVR provider,
sensor and classification contracts in their own domains only.

## Operator walkthrough

1. Use the synthetic store from stage 01. Enable attribution before posting.
   A kiosk can keep all options off. A clothing shop can use shared commission
   and voluntary challenges. A furniture shop can use a list of verified
   product codes. A restaurant can use collective credit and a shared pool.
   A self-service branch can restrict comparisons and review POS mappings.
   Register exceptions for order attribution still apply before checkout.
   Staff periods cover the branch, including staff without registers.
2. Under Sales and loyalty open Incentives. The owner can block features at
   organization, business or branch level. The union of denials applies.
   Owner restrictions govern new editions and enrollment. To stop accrual
   on an existing agreement, pause it explicitly. This fixes the last
   eligible sequence and preserves existing work and claims. Close after
   the agreed end. A new edition cannot overlap any published period.
3. A branch manager enters comma-separated synthetic seller or cashier IDs
   and a local date. Each draft is immutable. Propose a replacement before
   approval for any change. Daily and weekly windows cover one or seven
   local days. Monthly windows start on the first. The exclusive end uses
   the stored time zone. The owner checks the roster, currency, sample,
   cap and reserve before publishing. Publication starts no earlier than
   the current time and excludes all previous receipt sequences. No
   retroactive credit from earlier orders or policies.
4. Try target 20000, rate 200, personal cap 5000, group target 75000,
   group bonus 101, stacking on and budget 10101 with two members. Enable
   commission, group, challenge and catalog. Enter tea as a product with
   price 10 points, one unit, one per person and ten days to redeem.
   The sample applies the rate to 100000 eligible minor units. Reservation
   is two maximum individual amounts plus one pool, even before enrollment.
   Stock is local to the edition. No automated allocation across editions.
5. Before the first sale and before declaring time, staff choose separately
   whether to participate in symbolic goals and in the group. A participant
   can leave the pool before the roster locks. Late arrivals start next
   period. Departures after lock retain their original claim. Never recycle
   IDs. Resolve work before moving accounts. Reassignment does not transfer
   any rights. Recognition requires both the feature and individual sharing.
   Hide again at any time. No peer amounts or comparative history are public.
6. Follow the stage 01 mobile example with shares 6000 and 4000. Both
   participants accept the proposal in Orders. Inspect receipt IDs, versions
   and net amounts in the period. An incomplete, disputed or unmapped
   proposal remains pending. Correct in Orders and collect fresh responses.
   A collective ticket adds its retained amount once without creating
   individual sales. A helper without any sales can share in the pool.
7. For an hours exercise enable work periods and ranking. Submit start and
   end timestamps with a UTC offset, break minutes and comparable task and
   opportunity codes. Record each actual work interval, including overnight
   intervals within the period. Split at period boundaries. At most 24
   elapsed hours per entry. Corrections replace a span by reference and
   invalidate validation. The owner or another independent manager checks
   the declaration and the opportunity against the synthetic roster.
   No login, register, sensor or observation supplies hours.
8. Refresh before reviewing a case. Staff submit a reason with an optional
   receipt ID. The reviewer verifies or accepts the objection. Correct
   attribution or time through its own evidence path. A decision alone
   never edits a receipt. No independent reviewer means the case stays
   open. The proposer, recipients, register operator, order creator and
   recorded credit approver cannot settle their own statement. Independent
   staff review split timing, corrections, declared self-purchases,
   possible duplicates, conflicts and large returns as leads only.
   Customer referrals and duplicate receipt checks stay in the customer
   program and checkout. Never use customer data for staff investigations.
9. Close after the end, resolve pending evidence first, reconcile and
   optionally record a synthetic external receipt. Reserve a benefit as
   the recipient. An independent reviewer approves, records delivery,
   releases an expired reservation or reverses a returned benefit.
   Refresh after a conflict or lost response. Check history before retrying.
   A reversal restores inventory and points. Expiry blocks use immediately.
   The reviewer releases expired reservations explicitly.

## Calculation and disclosure

All currency values use integer minor units. The immutable receipt amount
already includes line discounts and any embedded tax. No separate tax
field exists in this contract. The basis is the retained amount. A category
is a published set of exact SKU codes. A missing breakdown or ambiguous
partial product return blocks settlement. A complete return has no remaining
base. Resolve missing evidence at the source or leave it pending. Never infer
a product. Excluded items do not earn the percentage. A fixed goal uses
total attributed net. Apply the base rate up to the optional per-ticket
threshold and the marginal rate above it. Round half up once, split by
largest remainder with stable ID ties, add one fixed goal bonus, then apply
the individual cap. Add the equal group pool only with explicit stacking
when commissions are active. Allocate remaining cents in ID order. Group
and individual credit never add to reported revenue.

One goal earns one symbolic star and the specified points. Full goal
multiples set a level up to five. Approved points survive later corrections,
using the maximum issued entitlement across snapshots, never their sum.
A lower recalculation shows the difference through successive statements.
There is no automatic debit or second award. Prior decisions remain intact.
Awards, compensation and adjustments are simulated estimates only.

Personal ranking needs voluntary participation, one task and opportunity
pair, all declared spans validated, receipt coverage, at least 60 effective
minutes and three valid participations for each of at least three peers
including the worker. Ties share rank. Measures are attributed retained
value, goal multiples, valid participations, distinct selling days and
progress capped at 100 percent. Never sum participation counts for
revenue. No rate for an unmatched, absent or incomplete participant.
These rehearsal thresholds have no empirical employment significance.

## Access and stage 06 contract

| Principal | Read | Change |
| --- | --- | --- |
| Seller or cashier | Own published periods, contributions, statements and claims | Own choices, visibility, hours, objections and reservations |
| Branch manager | Branch roster, budget, signals, decisions and statements | Propose and independently review other proposals |
| Owner | Organization branches | Restrict, publish, pause and independently review |
| Administrator, customer, NVR | None | None |

Use authenticated POST /api/v1/team/incentives with Origin, CSRF and a
UUID Idempotency-Key. Allowlist only list and view for future read tools.
Pass branch_id and an authorized period id for view. Do not expose a
generic command interface to a model. Use the actor's projection, never
a privileged service identity. No export. List returns up to 100 recent
visible drafts or published periods. Read source, as_of, zone, currency,
rules, version, start, end, provisional and status. Compare people by
the caller's own ID against snapshots and lines by receipt id and version.
A null fee or incomplete flag means abstain. Missing hourly or ranks
means abstain. Use the approved snapshot for historical amounts, the
current projection for estimates and the journal for revenue. Staff
questions must not disclose colleagues, internal review IDs or customer
data. Use sales/orders history for receipt credit, list for queue and
sales/campaigns review for authorized customer budget questions.

The server serializes revision checks, stock reservations, immutable
evidence, retry keys and audit. Close and adjustments also require the
reviewed source stamp. Stale requests fail with conflict. The estimate
reads at most 5000 attributed receipts per period and refuses overflow
instead of truncating. Use short periods and at most 50 members. This is
a bounded rehearsal, not a high-volume payroll engine. The synthetic
database retains evidence until the entire isolated trial is retired.
Avoid personal free text. Monitor free space and protect backups.

Restore to a fresh file. Sales freeze blocks the rehearsal. Compare
external test receipts, period versions, outstanding reservations and
post-snapshot decisions against an independent record before owner
resume. A restored file alone cannot detect every later write. Recheck
grants and unpublished drafts. To remove, pause active periods, finish
reviews and deliveries, disable team and retain the upgraded schema.
Downgrade only with the matching backup and reconciled subsequent work.

## Acceptance matrix and recovery evidence

| Case | Existing path and extension | Local evidence | Recovery |
| --- | --- | --- | --- |
| H1 | Original anonymous purchase and scoped opt-in | Orders.test_shared_and_direct, Campaigns.test_isolation and Incentives.test_private cover two organizations and two branches each | Keep disabled |
| H2 | Mobile order, mixed tender and one proposal | Orders.test_atomic, test_contention, test_revocation_and_stale_review, test_competing_checkouts, test_expiry_restore_and_reissue and Incentives.test_combined | Retry original key and inspect receipt |
| H3 | Net and exact shares from the journal | test_shared, test_rounding_and_expiry, test_late and test_independent_correction | Append a reviewed statement and retain prior amounts |
| H4 | Personal declarations and matched opportunities | test_hours, test_cohorts, test_collective, test_private, Orders.test_pos and Sales.test_team | Correct, revalidate or abstain |
| H5 | Existing TOP 3 and TOP 10, separate staff inventory | Campaigns.test_limits, test_aliases, test_portal_and_close, Orders.test_campaign_stock and Incentives.test_late | Review late evidence and reverse once |
| H6 | Immutable event plus audit in one writer | test_late injects rollback at close and delivery, restores an outstanding reservation under freeze and checks a stale statement. test_terms retries after reopening. Existing order, database, campaign and sales recovery tests also ran | Restore to a new path and verify later receipts |
| H7 | Reuse sales journal indexes and add only scoped event and unique retry indexes | Measurements below | Disable the feature without changing checkout |
| H8 | Existing staff and portal builds with lazy staff periods | See the operator exercises in this guide, the sequence index and campaigns.md | Rehearse with an isolated database and retire it |

The combined fixture posts two A for 600 UYU total and one B for 400,
with 300 cash and 700 card. One receipt survives retry. The customer
gets ten loyalty points and one campaign gift consuming ten campaign
budget units. Neither changes sales. Staff earn 12 and 8 UYU at 200
basis points. A 250 return leaves 750 in eligible sales, 9 and 6 in
individual commission and a separate 1.01 group pool. Two group volunteers
receive 0.51 and 0.50 in stable order. With one volunteer the entire
pool goes to that volunteer. A full return after close leaves zero current
estimate and preserves issued points. A 0.25 sale rounds to a single cent
at 2 percent. The 60 percent share receives it. A separate tier test
compares gross 1000 with the official report and checks zero reconciliation
mismatches. Customer balances and staff credits never reconcile to one
combined monetary figure.

### Reproduction

Windows, Python 3.11.18, Ruff 0.17.8, mypy 2.5.0, Node 24, Vite 8.4.4.
Use the locked commercial test environment and cached frontend packages.

    python -m unittest discover -s commercial/tests
    python -m unittest commercial.tests.test_incentives
    ruff check commercial
    ruff format --check commercial
    python -m mypy --strict --follow-imports=silent commercial
    python -m commercial.tests.order_load
    python -m commercial.tests.incentive_load

From commercial/web run

    npm ci --offline --no-audit --no-fund
    npm run i18n:check
    npm run lint
    npm run build
    npm run e2e -- --workers=2 --timeout=90000 --grep "incentives:|orders:|campaigns:|team:|sales:|independent customer"

Commercial discovery passed 143 tests in 121.360 seconds. A subsequent
full refund assertion and weekly hours fixture passed a focused rerun.
Ruff, formatting, strict mypy on 76 files, translation parity, lint, types
and both builds passed. Lazy Incentives measured 11.93 kB, 3.97 kB gzip,
and Sales 26.96 kB, 8.00 kB gzip. No lockfile change. Thirty production
browser cases passed in 2.1 minutes across desktop, tablet and 375 px.
Separate owner, manager and seller contexts exercised proposal, keyboard
approval and private refusal in Spanish high contrast. Seller and cashier
contexts exercised handoff and lost confirmation. The portal uses its own
isolated backend fixture. The combined accounting test uses one ASGI store.
Browser checks cover labels, focus and overflow, not screen reader acceptance
or a physical scanner. No development server was used.

Run python -m commercial.deployment.package . stage03.zip and
python -m zipfile -t stage03.zip from the committed build. Extract to an
empty temporary directory, copy commercial/deployment/rehearse.py there
and run python -m rehearse. The first run found an obsolete schema 12
expectation. Updated the assertion to 13 and checked the event table.
The package from d62a8a5df passed the repeated offline rehearsal.
The disposable store used 1028096 bytes. Backup took about 46 ms and
restore 47 ms. This is a small fixture, not a storage capacity estimate.

The NVR tree is unchanged. The stage 01 network-isolated Linux procedure
with preloaded Keras applications and a generated version file passed 93
directed tests in 5.647 seconds on the inherited tree. The same
node web/e2e/scripts/lint-specs.mjs check before and after reproduced
20 existing errors in 49 files. No Frigate API, WebSocket or generated
contract changed. No full NVR suite, real inference, physical operations,
external integrations, field acceptance or live compensation trial.
Stage 06 owns question routing. Stages 08 and 09 retain cross-domain
workload and field acceptance gates.

### Load and limits

Two concurrent operators, 100 ASGI calls per cell. Inclusive p50 / p95 /
p99 in milliseconds. Run order_load on the parent and the upgraded tree.
The predeclared checkout, queue and ranking targets were p95 under 250 ms
and p99 under 1000 ms. Review is the separate full campaign response.
The staff benchmark uses three volunteers, three shared receipts, one hour
each and two readers. Only the customer population grows. The parent has
no staff-period read. Do not infer support for 10000 staff or general
throughput from these measurements.

| Profiles | Path | Parent | Stage 03 |
| --- | --- | --- | --- |
| 100 | Overview | 13.82 / 19.11 / 36.35 | 13.37 / 22.36 / 35.01 |
| 100 | Purchase | 14.68 / 21.26 / 24.91 | 15.07 / 20.54 / 22.12 |
| 100 | Queue | 10.54 / 17.27 / 18.86 | 9.90 / 16.14 / 18.17 |
| 100 | Ranking | 22.68 / 34.27 / 38.16 | 24.04 / 30.11 / 31.91 |
| 100 | Review | 19.35 / 32.11 / 43.14 | 20.42 / 28.58 / 46.53 |
| 100 | Staff | unavailable | 20.81 / 29.45 / 44.81 |
| 1000 | Overview | 15.66 / 21.37 / 26.95 | 14.45 / 19.40 / 23.82 |
| 1000 | Purchase | 15.24 / 23.51 / 27.59 | 14.91 / 25.37 / 28.37 |
| 1000 | Queue | 9.09 / 14.89 / 16.58 | 9.52 / 15.32 / 16.55 |
| 1000 | Ranking | 27.13 / 32.57 / 35.48 | 28.61 / 37.18 / 50.16 |
| 1000 | Review | 29.34 / 34.35 / 50.89 | 32.10 / 43.52 / 53.14 |
| 1000 | Staff | unavailable | 21.00 / 27.42 / 30.61 |
| 10000 | Overview | 15.10 / 22.58 / 24.98 | 14.58 / 20.37 / 22.40 |
| 10000 | Purchase | 14.21 / 23.59 / 25.40 | 15.40 / 22.89 / 24.43 |
| 10000 | Queue | 9.58 / 15.65 / 18.78 | 9.73 / 16.07 / 20.56 |
| 10000 | Ranking | 61.47 / 73.70 / 77.63 | 69.15 / 95.17 / 100.94 |
| 10000 | Review | 253.21 / 314.04 / 336.42 | 269.70 / 383.44 / 426.00 |
| 10000 | Staff | unavailable | 22.52 / 32.38 / 38.92 |

An experimental journal time index coincided with a 349.06 ms review
p95 at 1000 and a busy failure at 10000. Removed it and repeated the
full measurement. Stopped the original slow synthetic worker and removed
its isolated store. The repeat overlapped part of that load. The separate
staff run overlapped tests. Its initial seeding attempt required a loyalty
program fixture, now initialized before seeding. The shared seed helper's
type now accepts the common sales fixture. No runtime change there.
Event indexing costs storage and writes only on rehearsal operations.
Full campaign review at 10000 exceeds the checkout target on both trees.
Keep it off the checkout path. No new ranking query runs on purchase.
