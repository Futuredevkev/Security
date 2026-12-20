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
