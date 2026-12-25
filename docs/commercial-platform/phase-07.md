# Phase 7 local commercial intelligence

## Operator workflow and acceptance

Open Sales and loyalty, select a branch and open Reports. Choose currency,
an inclusive end date and 1 to 366 days. For trends choose a date before
today. The comparison refreshes independently of the existing daily report.
Use the guided questions for net change, ticket calculation and returning
buyers. Print the report with its scope and evidence reference. Protect
printed copies. Keep all evaluation synthetic.

- Owners and administrators can compare within their organization. Managers
  are restricted to their branch. Cashiers cannot read comparisons. Sales
  must be enabled. Frozen operations prevent a new comparison. Grants are
  checked again before the audit write and release.
- The sales/read action brief accepts the report filters. The two adjacent
  windows use original posting dates. The displayed zone is the current
  organization setting. Review historical zone changes separately. Only
  posted sales_day rows count, including posted imports. Gross less posted
  refunds and voids gives net in minor units. Surviving value divided by
  surviving tickets rounds half up. Later returns can restate that average.
- The change subtracts prior net from current net. Require a posting each
  day in both windows and exclude today from comparisons. Even then, daily
  activity cannot prove complete coverage. Advice prioritizes missing
  evidence, increased returns, fewer purchases, falling net and finally
  monitoring. Check receipts before drawing conclusions about causes.
- With customers enabled, sales_cohort contributes distinct active members
  with surviving purchases, active branch profiles, segmentation permission
  and no pending closure. Retention divides the intersection by prior
  buyers. The comparison hides the rate for incomplete periods or an empty
  base. Missing returns are observations only. Small groups can be sensitive.
- Owners and administrators can edit a local 500-character draft for the
  selected branch and its loyalty program. A comparable gap suggests a
  return invitation, otherwise the template asks for feedback. Closing,
  refreshing or leaving discards edits. No audience, contact details,
  offer issuance, persistent draft, transmission or external AI. Segmentation
  does not authorize contact. Require purpose, channel and suppression review.

## Verification and recovery

For sales-v1, compare the response evidence with the scoped daily rows and
reconcile against posted receipts. Recompute eligible counts on the same
snapshot. Remove digest from the JSON response and compute SHA-256 over
Python json.dumps with sort_keys=True, separators=(",", ":") and default
ASCII escaping, encoded as UTF-8. Compare the hex value with the sales.brief
audit resource. This identifies the aggregate response, without proving
source authenticity. Changed permissions, corrections or scope can change
the digest. No historical source snapshot is stored by this feature.

At most 732 daily rows and 50,000 positive member-day rows enter a result.
One extra indexed row detects overflow before release. Shorten the period
on limit or unsafe integer errors. No query text is accepted. Retrying an
unchanged snapshot reproduces the same result with a separate audit event
per successful read. After interruption refresh, verify grants, run sales
reconciliation and investigate differences before use. For recovery follow
the phase 5 isolated backup and restore procedure. Schema 008 and dependency
locks are unchanged. Roll back both commercial bundles and backend together
to phase 5. Retain audit history.

## Local evidence

Commercial unittest discovery passed 96 tests. After extending assertions,
three targeted tests passed again for the digest, retained intersection,
resource cap, member privacy and closure. Synthetic leap-day projections
exercise arithmetic separately from ledger reconciliation. Foreign owner,
cashier, malformed query and date denials are covered. Ruff check and format,
strict mypy after fixing a test annotation, locale parity, ESLint, Prettier,
TypeScript and both production builds passed. The split-payment report
scenario passed twice across desktop, tablet and mobile Chromium through
the in-process bridge. Independent read-only review prompted draft edit
preservation across language changes, browser input precautions and clearer
partial retention handling. Representative concurrent costs, accessibility
with actual devices, Linux regressions, field accuracy, privacy, marketing
approval and disaster recovery objectives remain pending. No pilot or release.
