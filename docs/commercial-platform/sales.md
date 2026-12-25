# Sales and loyalty operations

Read the [foundation](foundation.md), [customer registry](customers.md), [ledger](loyalty.md) and [portal](portal.md) guides together. This is local operational tracking. Staff still handle the actual payment, fulfillment, fiscal document and return outside this system. Never store personal or payment credentials in receipts, reasons, product codes or reward names.

## Installation and authority

1. Use a private synthetic installation until field, privacy and recovery gates are signed off. Stop commercial writers, back up with the installed version and retain its executable, database, secret and configuration together under restricted access. Start the new staff release first. Revisions 004 through 007 install on the separate commercial database even with features disabled.
2. Enable `sales: true` in the private staff JSON for anonymous checkout. Enable `customers: true` for membership. Keep `portal_origin` absent unless setting up the independent customer application. Build both bundles from the locked web workspace. No NVR API, camera credentials, MQTT stream or external service is required for sales.
3. Use one authoritative database on local storage. Keep the writer local, maintain the host clock and preserve the secret across restarts. Never synchronize live files between tills. Configure the organization currency and time zone before opening shifts. Close shifts before changing either. Publish the program at its intended host branch before sharing it.
4. A cashier uses their assigned branch and selects a register. An owner explicitly assigns register privileges to other operators. An account update removes explicit assignments. Close or independently count an abandoned shift before another person takes over. Managers review corrections and reports. Owners control register grants, program holds, rights exports, aggregate downloads and recovery. Program changes require an admin or owner.

## Counter procedure

- Count the float and open one shift. Record cash deposits and withdrawals separately with a reason. Enter money in the UI in major units. The API uses integer hundredths in the shift currency. Split cash, card, transfer and other payments exactly. Optional item amounts are line totals. Do not multiply a line total again.
- Use a unique document reference per register. References are normalized to uppercase. A repeated amount without a reference within 60 seconds needs explicit acknowledgment. The warning cannot establish uniqueness for independent commands.
- Leave the customer blank for anonymous sales. For voluntary credit, type or scan a code with a keyboard reader. Obtain registration and separate program consent, with independent segmentation permission. Confirm the preview. A changed version or award requires a fresh preview. A purchase does not establish a verified visit.
- Check the current reward, tier, available balance and price with the customer. Require a separate authorization as described in the portal guide. A presentation alone never spends points. Fulfill products, discounts and benefits manually according to the published offer. Confirm coupon use independently. Document physical fulfillment outside the app before approving a reversal.
- If a reply is lost, keep the original operation key and use status or retry the same body with the same key. The staff browser keeps the key across reloads. Verify the shift history before discarding an unresolved attempt. A restored receipt omits one-time credentials. Reissue them after verification. Use one active checkout tab per register.
- Request a return against its original operation. Allocate a partial return to remaining original channels. Full cancellation requires an untouched ticket. A separate supervisor checks the evidence, remaining payment channels and cash, then approves or rejects. Approve before closing the requesting shift. The original seller cannot approve their own return. Resolve stale requests by rejection and a fresh request. Record adjustments with a reason and independent approval.
- Count closing cash, report discrepancies and retain the independent count. Review open requests, verification backlog and reconciliation regularly. A hold permits new earnings but prevents spending. With no connection to the authority, stop sales entry and redemption. Record any outside transactions separately for controlled reconciliation.

## API and reports

POST to `/api/v1/sales/read` or `/api/v1/sales/write` with the staff session, approved Origin, CSRF header, branch, action and applicable register. Supply a UUID Idempotency-Key on writes. See `commercial/sales_inputs.py` for the discriminated request types. Reads can refresh expiry, record an audit event or trigger a safety freeze. Requests and history use bounded pages. For subject access combine the registry export with all pages of owner-only `rights`. Review the recipient and secure the output. Close before erasure. Economic evidence survives unlinking. Protect backups separately.

Reports span 1 to 366 local calendar days in one currency. Posted net equals gross sales less returns posted during the period. Average ticket divides retained value by surviving original tickets, rounding to the nearest minor unit. Returns can therefore change a historical average without changing historical cash. Identified ticket share uses all purchases. Repeat buyers have more than one surviving ticket. Retention compares consenting buyers with the immediately preceding equal period. Frequency counts distinct purchase days. The minimum count filter uses surviving tickets. Recency uses days since the most recent surviving purchase through the selected end. Rankings use current permissions, balances and recorded tiers. Tiers refresh on account activity. Distance is indicative and does not reserve stock. Never publish the ranking.

Points issued and spent measure gross flows. The issuance cohort measures allocations from period credits to redemptions still in force as of the report. Outstanding points are current positive linked balances less expired lots. Shared balances may appear at several branches. Do not sum those branch figures. All periods are marked partial because outside sales may be missing. Ticket-to-entry conversion uses aggregate counts only, requires a midnight boundary and a single non-calibration revision with one usable observation per five-minute slot. Missing coverage or zero denominators remain unknown. No customer is joined to an observation. Treat the ratio as an indicator, never as a count of unique purchasers.

## Failure and rollback

A single transaction covers receipt, journal, payment allocation, points, stock, audit and a durable verification job. The local worker processes at most 50 jobs per transaction and backs off on contention. Check pending count, oldest age, last success and failures. Schedule full reconciliation outside busy periods. A failed check freezes the organization. Preserve evidence, investigate and reconcile against independent till records. Never clear failed jobs or edit balances manually.

Disable the portal at the gateway and stop its process first. Set sales off and remove portal configuration, restart staff and retain the upgraded database. For recovery, use the [backup and restore procedure](foundation.md) to a new private path. A restore freezes sales, invalidates sessions and assignments, revokes portal credentials and unlinks memberships. Verify every branch, including inactive tills, against independent receipts, refunds, redemptions and counts since the snapshot. Resolve differences before the owner records a resume reason. Internal agreement cannot prove that a snapshot contains every later transaction. Reauthorize staff and verify customers independently before new enrollment or approved adjustments. Never revive old proofs. An older release requires its matching pre-upgrade backup and a separate plan for newer transactions. Never point it at a newer schema. Revision 007 indexes closed membership links. Upgrade staff and portal together.

## Where each screen is

| Area | Screens |
| --- | --- |
| Counter | Checkout, orders, operations, approvals, imports |
| Customer club | Membership, campaigns |
| Management | Reports, reconciliation, incentives, team, staff assistant |
| Setup | Program, register access |

Each worker only sees the screens of their role. An area reopens the last screen
used in it, and its counter adds up what is waiting inside.

Screens show the first 8 characters of an identifier. Select it to copy the
full one, for forms that ask for it.
