# Commercial installation, training and support

Use only disposable synthetic data in this exercise. No network service,
device, staff record or external provider is needed. Keep the NVR untouched.

## Prepare the test station

1. Check the release commit and both package locks. Follow the environment
   and dependency steps in [foundation](foundation.md#prepare) and
   [validation](phase-02.md#reproduction). Use Python 3.11 with SQLite
   supporting STRICT tables, JSON functions and window functions. Verify
   with the storage and loyalty tests before using a copy.
2. Keep private local storage separate from recordings. Reserve scratch
   space for the original, WAL, backups, restored files and load fixtures.
   Restrict access to operators responsible for recovery. Keep logs outside
   the checkout. Never collect QR codes, passwords, personnel details,
   receipts, import rows or database copies in a support ticket.
3. Build staff and portal together from the same revision. Set
   COMMERCIAL_PYTHON to the absolute interpreter path. From commercial/web
   run `npm run e2e -- --workers=2` with local Chromium. The tests use
   in-process bridges and disposable settings. Do not start a listener.
   Confirm both bundles load, roles stay scoped and logout removes access.
   For an approved future installation, use the separate private host and
   certificate procedures in [foundation](foundation.md) and [portal](portal.md).
   A bridge pass cannot validate a gateway or certificate.

## Practice a shift

- The owner verifies organization, branch, local day, currency and register.
  Assign distinct test credentials and least privilege. Test a denied branch.
  Check language, keyboard navigation, visible focus and dialog dismissal.
  Check [Insights](insights.md) coverage before interpreting comparisons.
  Mark missing intervals unknown. Keep calibration separate.
- Use [Customers](customers.md) for voluntary consent, visits and rights.
  Continue anonymous checkout if enrollment is declined. Use [Sales](sales.md)
  for shift opening, payment totals and original-channel refunds. Check
  [Loyalty](loyalty.md) terms and available points before confirmation.
  Use the [portal](portal.md) for synthetic self-service. Never infer
  identity from a camera or accept an expired proof.
- For [Team](phase-08.md), managers check opportunity and breaks before
  offering a goal. The cashier chooses whether to accept and claims eligible
  manual tickets before close. Refresh after returns. Check evidence with
  an independent owner for appeals. Suspend recognition during review.
  Stop if credentials were shared or attribution is disputed. Preserve
  evidence privately. Never use these results for compensation.
- Compare [import](phase-05.md) links and posted amounts with shift history.
  Resume from saved progress. Exclude unresolved duplicates explicitly.
  Close only after resolving pending work and comparing cash and returns.
  Review [recommendations](phase-07.md) against source totals and periods.
  Keep campaign drafts offline.

## Triage and recover

Record time, release, schema, affected module, role, synthetic scope,
status, duration, retry count and reproducible steps. Redact identifiers.
Escalate suspected disclosure immediately and suspend the affected access.

| Symptom | Operator response |
| --- | --- |
| Access denied or stale version | Check scope, active assignment and current state. Request owner review. Never borrow credentials. |
| Timeout or 503 | Pause intake. Check free space, verification backlog and lock pressure. Look up the receipt. Retry uncertain commands only with the same key and body. If the key was lost, reconcile before acting. |
| Missing credit or wrong stock | Freeze affected activity, preserve evidence and compare ledger, allocations, returns and stock. Escalate to the owner. Never edit SQLite balances or clear jobs. |
| Unreadable screen or inaccessible control | Record locale, viewport, input method, theme and focus sequence. Stop before confirmation if the action or amount is unclear. |
| Restore or upgrade failure | Keep intake closed. Preserve both copies and capture the failed revision. Follow the isolated procedure below. |

Before upgrading, stop portal and staff activity. Use the matching old
release to take a [consistent backup](foundation.md#recovery-and-disablement).
Keep the original and snapshot protected. Rehearse migration on a separate
copy with the matching backend and both bundles. Check schema 009, integrity,
foreign keys, tenant counts and ledger reconciliation. Use the restore
command on a matching snapshot to an unused private path. Never overwrite
the source. For rollback use the prior release and its matching snapshot.

After restore verify sessions, portal proofs and assignments are invalid,
observer grants disabled, occupancy unknown, customer enrollments closed,
sales frozen and open Team goals revoked. Compare later receipts, refunds,
stock, pending imports, consent withdrawals, deletion requests and appeals
with independent records. Recheck branch access and reauthorize only after
owner review. Keep unresolved copies isolated. Record elapsed time, last
verified operation and any loss. An offline exercise ends with intake closed.
