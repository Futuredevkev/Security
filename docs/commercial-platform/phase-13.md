# Phase 13 | Fictional store pilot

## Local rehearsal

Use the private stage from [phase 12](phase-12.md) with Chromium available.
Run the new regression from the phase 13 repository root. Run browser
checks from the matching clean build directory. These checks use disposable
in-process applications. Never enter real data or connect payment devices.

~~~powershell
& $py -m unittest commercial.tests.test_sales.Sales.test_pilot_shift_snapshot_boundary
$env:COMMERCIAL_PYTHON = $py
Push-Location "$stage/commercial/web"
node node_modules/@playwright/test/cli.js test --project=desktop --workers=1 --timeout=120000 --grep 'sales: split|sales: lost|sales: cashier|imports: reviewed|independent customer|team: scoped'
Pop-Location
~~~

The new API and SQLite regression passed in 9.389 seconds. Ruff checks,
format and strict mypy passed for the changed test. The following expected
values use decimal currency units. The API uses integer minor units.

| Step | Independent expectation | Observed |
| --- | --- | --- |
| Open and sell | 500.00 opening, 150.00 cash and 100.00 card | Replayed key returned the same receipt |
| Refund | Cashier requests 50.00 cash | Self-approval denied, owner approved |
| Back up | 200.00 net, one ticket | Snapshot taken before second purchase |
| Sell and close | 125.50 cash, drawer 725.50 | Zero difference, two tickets, 375.50 gross, 325.50 net |
| Restore separately | Last sale and closing outside snapshot | One ticket, net short by 125.50, intake frozen |

Both copies reported zero internal reconciliation mismatches. A consistent
snapshot cannot reveal receipts created after it. Require the last receipt,
shift close, cash count, card settlement and refund records from independent
sources. With any missing evidence keep sales frozen, preserve both copies
and escalate to the owner. Never replay a charge to reconstruct a receipt.
Reconcile later consent withdrawals and pending imports separately.

Six desktop Chromium scenarios passed on the existing build in 4.1 minutes
and again on the clean build in 1.5 minutes. They covered scoped Team
history, split tender and duplicate receipt, lost acknowledgment after
reload, partial refund with separate approval, reviewed offline import
and the customer portal including QR, permissions and logout. The runs
used separate fixtures and extended test timeouts under laptop load.
No operational latency target follows from these durations.

## Before a store trial or sale

1. An installer should inspect the target host, replace the failed USB
   camera, verify simultaneous streams, accelerator capacity and storage,
   and repeat [video checks](phase-11.md) with independent reference
   counts. Compare recordings with commerce off and on for a full shift.
   Include peak traffic, network loss, MQTT restart and disk pressure.
   Investigate any unexplained gap, duplicate count or NVR degradation.
2. The owner should define acceptable counting error, latency, outage
   duration and recoverable loss before testing. Confirm service isolation,
   secure origins, broker access, off-host recovery and update rollback
   with a second operator. Do not reopen with missing receipts.
3. Cashier and supervisor should rehearse their actual scanner, printer,
   tender workflow, inventory, offline imports, refunds and close against
   independent totals. Confirm anonymous service, accessible navigation,
   account revocation and incident escalation. Stop on unauthorized access,
   a duplicate economic effect or an unexplained balance.
4. Obtain separate authorization for site work, real information and
   release. The owner handles policy and legal review. Keep biometric
   capture off. Validate supplier contracts, support ownership and
   distribution rights before sale. No live provider or customer site
   participated in this rehearsal.
