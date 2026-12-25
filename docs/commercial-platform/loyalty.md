# Loyalty policy and accounting

The local commercial SQLite writer is the authority. Use the same transaction
for identity checks, sales entries, loyalty, audit and the durable command
receipt. No worker, network or NVR is needed for a committed award. A lost
reply must be resolved using the original operation key. Never regenerate a
key simply because a request timed out.

## Scope and lifecycle

A program belongs to its host branch. The first saved version fixes currency
and time zone from the organization. New earning from sales requires a matching
currency. A fresh branch of the same business can join an active host instead
of founding a different program. Sharing requires the same database. A shared
program can have one independently verified link per member per branch.
Operators must verify both identities and record permission before linking.
An existing account cannot be merged, reassigned or transferred by this flow.

The account balance, purchase ordinal, tier, caps, redemption stock and daily
visit benefit are program-wide. History, local movement sequence, coupon use,
purchase count, spend, segmentation permission and optional birthday month
are branch-specific. Staff cannot read the birthday month through the account
view. Withdrawal deletes the month. A closed link removes that branch's
identity mapping. A closed branch cannot reattach that shared membership,
even if another branch still has an active link. Obtain fresh consent for a
new membership with no prior history. The final unlink deactivates membership. Pseudonymous
financial rows remain for reconciliation, corrections and approved retention.
A pending portal closure blocks new use through that identity. Never interpret
an erased identifier as proof of anonymization. Timing and referential data
still warrant privacy controls.

### Manual spending hold

A host can suspend spending across all participating branches. Both changes
invalidate unused physical and portal approvals. While held, normal awards,
refunds, corrections and expiry continue under their effective terms. Positive
balances display as pending with zero available. Release after reconciliation
makes only the remaining unexpired balance spendable. There is no replay of
awards. The hold is a local operational control. It cannot synchronize separate
databases or authorize disconnected branches. Never operate two independent
copies of the same program.

## Configuration

The editor checks the latest saved version. Each save appends an immutable
snapshot. Drafts never activate. The highest published version whose UTC
start has arrived wins. To supersede a planned version, append a newer
published snapshot that starts no later than the planned one. The active
version applies at confirmation. A simulation is a hypothetical first ticket
at the current time unless more context is supplied. A real customer preview
also includes prior activity, SKUs, category, caps and consented benefits.

* Money uses integer minor units. With UYU, unit 10000 and points 1 earn one
  point per 100 pesos. Compute amount times points times rate divided by
  unit times 10000. Round once, down or half up. Add bonuses after rounding.
* The highest qualifying spend threshold sets the next tier. A zero-day
  window uses lifetime retained spend. Other windows use the preceding
  rolling N periods of 86400 seconds. Grace extends the window only for
  maintaining the current tier. Evaluate at access and after each sale or
  refund. Record observed transitions. A sale uses the pre-sale tier.
* Every configured Nth retained purchase earns its frequency bonus. Returns
  do not retroactively reprice subsequent tickets. The first recorded sale
  can reward an active referrer once. A full return reverses that referral.
  Verified visits earn separately at most once per local calendar day.
* Promotions use UTC half-open intervals and local ISO weekdays. Optional
  conditions include branch, exact tier, ticket minimum, exact SKU presence,
  birthday month and elapsed whole days since the last retained purchase.
  Recovery requires prior activity. Birthday promotions apply to qualifying
  purchases throughout the matching month. Configure caps accordingly.
  Process descending priority with ascending ID ties. A first exclusive
  match stands alone. Later exclusive matches cannot displace prior matches.
  Multipliers add increments above 10000 basis points to the tier rate.
* The per-operation ceiling bounds purchase, visit and referral awards.
  Optional daily and monthly limits apply to gross purchase awards per
  member in program time. Zero disables a period cap. Refunds do not reopen
  capacity. The receipt stores the effective cap, eligibility and applied
  promotions, ordinal, tier, rate, original version, bonus and rounding.
  Rules cannot execute scripts or query arbitrary data.

## Ledger and recovery

Movements are append-only. The signed balance equals the movement sum.
Available lots equal the positive balance after expiry. New awards pay down
debt first. Corrections require separate authorization. Manual deductions
cannot create debt. Credits expire at their own original UTC deadline in
86400-second days, with zero days meaning unlimited. The next account
operation posts overdue expirations before spending. Outstanding totals
exclude expired lots even before that posting.

Debits consume earliest expiry first, breaking ties by sequence. Immutable
allocation rows track the source of each debit. Rewards have stable IDs
and lifetime stock ceilings. Editing a reward does not reset claims.
A coupon has one use in its issuing branch, a fixed expiry and a limit of
50 outstanding coupons per customer there. Used coupons cannot be reversed.
An approved reversal restores stock and the unexpired allocations under their
original deadlines. Expired allocations restore zero points.

Reprice cumulative returns on the retained amount using the original version,
ordinal, tier, promotion context and cap. A partial return has no item-level
attribution, so SKU eligibility remains that of the original ticket. A full
return earns zero. Subtract already revoked and expired units before posting
a new debit. Take the original lot first. A return after spending can create
debt. Future credits offset it before another redemption. Corrections remain
possible after identity deletion through the original operation ID.

Reconciliation checks movement sums, surviving lots, retained sales, ticket
counts, branch totals, lot deadlines, redemption allocations and stock claims. A mismatch requires investigation. Do not edit
the journal or blindly rebuild balances from an unverified source. Restore
only a validated standalone snapshot and follow the commercial recovery
procedure, including independent checks for operations after the snapshot.
Restoration revokes customer access and unlinks identities. The ledger remains
available for corrections. Fresh consent alone cannot reconstruct prior links,
balances or coupons. Preserve independent evidence and review claims before
authorizing any manual adjustment. Disabling sales preserves the ledger. Never downgrade a live schema by
dropping tables or reinstalling an older executable over new data.

Run the synthetic suite with
`python -m unittest commercial.tests.test_loyalty`. Tests use temporary
databases and independent writer transactions. They do not establish
capacity for a particular merchant or hardware configuration.
