# Transversal Operational Flow Audit

- **Audit branch**: `codex/operational-flow-audit` (`6230d59a3bc1a283a0ccedaf9a2404b88c9b8bff`)
- **Audited commit (parent)**: `8fb2aa9deb87a4a478f5195678952a00d65702f0` (`codex/reward-recovery-validation`, schema version `20`)
- **Remediation status**: **All 11 findings (`AUDIT-01` through `AUDIT-11`) implemented and verified in stacked single-purpose branches through schema version `21`** (see Section 6 below).
- **Baseline reference**: `codex/product-quality` (`bb2031cf8d9fe9dfe16775750bd7bf560f6842d9`, untouched)
- **Scope**: End-to-end code review of operational flows outside the core rewards and private-contact delivery path, checking in every module: who initiates the event, who must learn about it, what they see, what they can do, what happens if nobody responds, what durable evidence remains, and how operators recover after an error.

> [!NOTE]
> **Scope discipline**: No direct dependency defect blocking the rewards and private-contact flow was found during this audit. All findings below concern adjacent commercial modules and are documented here with minimal reusable remediation proposals and suggested follow-up branches for explicit owner prioritization, without starting a second rewrite of the platform.

## 1. Priority Summary

Priority order enforced by this audit: (1) data exposure, (2) loss or double delivery, (3) operational deadlock or block, (4) operational friction or missing safeguards.

- **Data exposure (P0)**: **0 confirmed defects**. Server-side RBAC, private-profile exclusion from reports/AI/exports, labor-vs-customer separation, and physical security isolation (`frigate/security_alerts/` vs `commercial/`) all hold in verified code.
- **Loss or double delivery (P0/P1)**: **0 confirmed defects** in posted economic ledgers (`sales_entry`, `loyalty_movement`, `campaign_award` all enforce atomic single-writer transactions and idempotency keys).
- **Operational deadlocks and recovery gaps (P1)**: **4 defects** (`AUDIT-01` through `AUDIT-04`).
- **Operational blocks and missing workflows (P2)**: **5 defects** (`AUDIT-05` through `AUDIT-09`).
- **Operational friction and UX clarity (P3)**: **2 optional improvements** (`AUDIT-10`, `AUDIT-11`) plus documented deliberate design boundaries.

| ID | Priority | Classification | Domain | Summary | Suggested Follow-Up Branch |
| --- | --- | --- | --- | --- | --- |
| `AUDIT-01` | P1 | `defect` | Sales / Verification | `sales_outbox.failed=1` permanently freezes the organization with no UI or CLI inspection/recovery path | `codex/sales-outbox-recovery` |
| `AUDIT-02` | P1 | `defect` | Sales / Refunds | Pending `refund`/`void` requests become permanently unapprovable once the originating shift closes | `codex/sales-shift-request-lifecycle` |
| `AUDIT-03` | P1 | `defect` | Team / Incentives | Unanswered or deactivated-worker credit attribution deadlocks incentive period closure | `codex/incentive-pending-recovery` |
| `AUDIT-04` | P1 | `defect` | Customers / Portal | Customers who enrolled via portal `invite` (no printed card) have no direct UI path for `activate`/`physical` recovery | `codex/customer-portal-recovery-ui` |
| `AUDIT-05` | P2 | `defect` | Customers / Loyalty | Mistaken cross-branch `loyalty.link` has no `unlink` correction without full customer closure | `codex/loyalty-link-safeguards` |
| `AUDIT-06` | P2 | `defect` | Customers / Portal | Portal self-closure requests (`portal_request`) render as read-only text in `Sales -> Review` with no action or benefit summary | `codex/portal-closure-review-workflow` |
| `AUDIT-07` | P2 | `defect` | Sales / Imports | Duplicate refund requests are not deduplicated; POS import conflicts block shift close with all-or-nothing exclusion | `codex/sales-requests-and-import-recovery` |
| `AUDIT-08` | P2 | `defect` | Mobile Orders | Returned orders lack reason/alert; deactivated seller strands a `taken` order; `Orders.tsx` lacks persistent uncertain-outcome recovery | `codex/mobile-orders-handoff-ux` |
| `AUDIT-09` | P2 | `defect` | Team / Incentives | `incentives.list` hides pending work; `deliver`/`reverse` lack confirmation and hardcode `reason="return"`; `team_revoke` fires on any user update | `codex/team-incentives-operability` |
| `AUDIT-10` | P3 | `optional_improvement` | Loyalty / Orders | No proactive banner for expiring points/coupons, low reward stock, or unaccepted vs accepted `credit_inbox` items | `codex/loyalty-and-inbox-clarity` |
| `AUDIT-11` | P3 | `optional_improvement` | Chat / Reports / Nav | Raw 32-hex IDs in `StaffChat` choices and staff review tables; missing pending badges on `Sales` tabs; uncaught `cents()` edge cases | `codex/staff-ui-labels-and-badges` |

## 2. Inventory of Reviewed and Unreviewed Flows

### 2.1 Reviewed Flows (Code-Verified on `8fb2aa9de`)

| Module Group | Flows Audited (Initiator -> Visibility -> Action -> No-Response -> Evidence -> Recovery) | Verified Source Files |
| --- | --- | --- |
| **Customers & Loyalty** | Voluntary counter enrollment, portal `invite` enrollment, alias edit, visit check-in, cross-branch `loyalty.link`, lost QR card / lost portal password recovery (`issue`, `activate`, `physical`), customer closure (`customers.close` and portal `Close` -> `portal_request`), owner `erase`, consent & birthday preferences, point accrual/expiry/debt, reward redemption & coupon use, rights export | `commercial/customers.py`, `commercial/loyalty.py`, `commercial/loyalty_rules.py`, `commercial/portal_access.py`, `commercial/portal_auth.py`, `commercial/portal_service.py`, `commercial/portal.py`, `commercial/contact_preferences.py` (`purge_on_close`), `commercial/migrations/005_portal.sql`, `commercial/web/src/Customers.tsx`, `commercial/web/src/Member.tsx`, `commercial/web/src/Program.tsx`, `commercial/web/src/portal/Auth.tsx`, `commercial/web/src/portal/Wallet.tsx`, `commercial/web/src/portal/main.tsx`, `commercial/web/src/portal/MyRewards.tsx` |
| **Employees & Incentives** | Staff creation, role/branch modification, deactivation, immediate session invalidation, voluntary shift goals (`team.py`), multi-feature incentive periods (`incentives.py`), opt-in/decline, private result & recognition sharing, shift-hours recording & validation, appeals & independent resolution, benefit catalog redemption/delivery/reversal | `commercial/service.py`, `commercial/store.py`, `commercial/team.py`, `commercial/incentives.py`, `commercial/incentive_rules.py`, `commercial/migrations/009_team.sql`, `commercial/web/src/Resources.tsx`, `commercial/web/src/Team.tsx`, `commercial/web/src/Incentives.tsx`, `commercial/web/src/IncentiveEditor.tsx`, `docs/commercial-platform/team-incentives.md` |
| **Orders, Sales, Refunds, Imports & Stock** | Register shift open/cash/close, counter purchases with optional loyalty preview/confirmation, uncertain-outcome retry (`useOperation`), `refund`/`void`/`adjust`/`reverse` dual-control requests and decisions, mobile pre-sale orders (`save`, `send`, `claim`, `release`, `return`, `cancel`, `convert`), credit attribution (`accept`, `dispute`, `correct`), POS batch imports (`preview`, `approve`, `sync`, `offline`, `retry`, `resolve`), post-commit verification (`sales_outbox` / `sales_freeze`), reward stock reconciliation | `commercial/sales.py`, `commercial/sales_verification.py`, `commercial/sales_reports.py`, `commercial/orders.py`, `commercial/order_rules.py`, `commercial/imports.py`, `commercial/web/src/Sales.tsx`, `commercial/web/src/Till.tsx`, `commercial/web/src/Orders.tsx`, `commercial/web/src/OrderForms.tsx`, `commercial/web/src/Credit.tsx`, `commercial/web/src/Imports.tsx`, `commercial/web/src/api.ts`, `commercial/web/src/salesApi.ts` |
| **Portal, Chat, Support, Reports, Insights & Physical Security Isolation** | Staff API routing and guards, Staff AI closed-tool chat (`/sales/ask`), synthetic assistance trials (`assistance.py`), sales reports and intelligence briefs, MQTT read-only person-crossing ingestion (`commercial/mqtt.py`), insights dashboard/anchors/exports, health & audit views, console CLI (`commercial/admin.py`), cross-tree isolation audit against `frigate/security_alerts/` | `commercial/api.py`, `commercial/admin.py`, `commercial/staff_chat.py`, `commercial/assistance.py`, `commercial/intelligence.py`, `commercial/mqtt.py`, `commercial/web/src/main.tsx`, `commercial/web/src/StaffChat.tsx`, `commercial/web/src/SalesReports.tsx`, `commercial/web/src/Intelligence.tsx`, `commercial/web/src/Insights.tsx`, `commercial/web/src/Tools.tsx`, `commercial/web/src/Monitoring.tsx`, `frigate/security_alerts/service.py` (and grep across `frigate/security_alerts/*.py`) |

### 2.2 Explicitly Unreviewed or Out-of-Scope Areas

1. **Core Frigate NVR runtime and root UI** (`frigate/` outside the `frigate/security_alerts/` isolation check, and root `web/`): unchanged by the commercial rewards work and outside this commercial operational audit.
2. **`local_ai/` model server internals**: verified only at the `commercial/staff_chat.py` authorization/fail-closed boundary (`_select`, `answer`).
3. **`commercial/insights/` mathematical forecast/queue estimators** (`forecast.py`, `occupancy.py`, `modules.py`, `export.py`): verified at API/RBAC/chat boundaries, not line-by-line statistical edge cases.
4. **`commercial/import_inputs.py` file parsers**: audited the `imports.py` batch state machine and shift-close coupling, not malformed CSV/XLSX/OCR grammar edge cases.
5. **Live external provider sandboxes, physical screen-reader hardware tests, and local legal review** (Uruguay Law 18.331 / Decree 64/020 / Registro No Llame): remain explicitly outside local automated validation.

## 3. Flow-by-Flow Operational Matrix (Origin -> Effect -> Recovery)

| Flow | Initiator | Who Must Know | What They See & Can Do | If Nobody Responds | Durable Proof | Error / Recovery Path |
| --- | --- | --- | --- | --- | --- | --- |
| Customer enrollment (counter / portal `invite`) | Staff / Customer | Customer (gets 1-time QR or web number) | Alias, language, optional visits; card shown once (`Credential`) | Invite expires in 600 s (`portal_access._TTL`) | `customer`, `customer_event` / `portal_event` | Re-issue card (`issue`); gap on cardless portal recovery (`AUDIT-04`) |
| Cross-branch loyalty link | `admin` / `owner` | Customer (in-person verification) | Shared balance across host branch | N/A | `loyalty_link`, `loyalty_consent(action='link')` | No `unlink` on mistake (`AUDIT-05`) |
| Portal self-closure | Customer (with password recheck) | Branch `manager` / `owner` | Private profile/photo/consents/push purged; `portal_request` listed as plain text in `Sales -> Review` | Customer stays frozen in `portal_request` indefinitely | `portal_event`, `portal_request` | Staff must manually close in `Customers` (`AUDIT-06`) |
| Counter purchase & loyalty earn | `cashier` / assigned staff | Customer (preview + final points) | Previewed points, resulting balance, receipt ID | Uncertain response locks `Sales.tsx` via `localStorage` key | `sales_entry`, `sales_receipt_key`, `loyalty_purchase`, `sales_outbox` | Query `sales/read(action="status")` and retry same key; verification failure deadlocks org (`AUDIT-01`) |
| Refund / void / adjust / reverse | Shift operator (`request`) | Independent `manager` / `owner` / `admin` (`Decisions`) | Pending list in `Sales -> Review` (no tab badge) | If originating shift closes, `refund`/`void` permanently returns `409 conflict` | `sales_entry(request)`, `sales_request`, resolving `sales_entry` | Reject stale request and re-open in new shift (`AUDIT-02`, `AUDIT-07`) |
| Mobile pre-sale order handoff | `seller` -> shift holder (`cashier`) | Cashier (queue/token), seller (status on manual refresh) | Draft items, prices, 5-min `O-` token, 5-min `taken` lease | Lease expires back to `sent`; order expires in 24 h | `mobile_order`, `order_event`, `sales_entry` | `return` lacks reason/alert; deactivated seller strands `taken` order (`AUDIT-08`) |
| POS batch import | Shift holder (`Imports`) | Manager/owner only if `conflict` or `paused` | Preview rows, step-by-step `sync`, `offline` pause after 3 tries | Blocks shift `Close` (`409 pending_import`) indefinitely | `pos_batch`, `pos_posting`, `sales_entry` | Manager `resolve` excludes entire remaining batch (`AUDIT-07`) |
| Staff shift goal (`team.py`) | `manager` (`offer`) -> `cashier` (`accept`/`claim`/`appeal`) -> `owner` (`grant`/`uphold`) | Cashier (must open `Sales -> Team` on right register); owner on appeal | Progress count vs target, symbolic star on shift close | Unaccepted offer ends with shift; appeal waits on owner | `team_goal`, append-only `team_event` | Any `users` update revokes open-shift goal (`AUDIT-09`) |
| Staff incentive period (`incentives.py`) | `manager` (`draft`) -> `owner` (`publish`) -> workers (`join`/`record`/`appeal`/`redeem`) -> independent reviewer (`validate`/`resolve`/`close`/`deliver`) | Workers and independent reviewer (no inbox or badge; must open each plan) | Private own metrics only; optional voluntary recognition badge | Pending credit acceptance, unvalidated shift, or open appeal blocks `close` | Append-only `incentive_event`, `order_event`, `credit_inbox` | Unanswered/deactivated worker credit deadlocks `close` (`AUDIT-03`, `AUDIT-09`) |
| Staff Chat & Assistance & Insights | Staff (`ask`, `assistance`, `insights`) | Caller only (read-only projections / ephemeral synthetic checks) | Bounded tables, warnings, revision digest, coverage status | `ask` cancels on disconnect or 8 s timeout; synthetic fixture expires in 15 min | `audit` log (revision hash only, no PII) | Safe fail-closed on freeze/disconnect; minor ID-label UX gap (`AUDIT-11`) |

## 4. Detailed Findings

### `AUDIT-01` (P1, `defect`): `sales_outbox.failed=1` permanently freezes the organization with no supported recovery path

- **Actor**: Organization `owner`, `Verification` background thread (`commercial/sales_verification.py`).
- **Evidence**:
  - `commercial/sales_verification.py:verify_page` (lines 48-55): sets `UPDATE sales_outbox SET failed=1 WHERE seq=?`, inserts `sales_freeze`, deletes `sales_check`, logs `"Economic verification failed, organization frozen"`.
  - `commercial/sales.py:Counter.apply` (`Resume`, lines 465-483): blocks unfreezing whenever `SELECT 1 FROM sales_outbox q JOIN sales_entry e ON e.id=q.id WHERE q.failed=1 AND e.organization_id=? LIMIT 1` matches.
  - `commercial/sales_reports.py:check` (lines 421-436): folds `failed` into `mismatches = errors + failed` without exposing failed outbox entries.
  - `commercial/admin.py`: provides no subcommand to inspect or clear failed outbox rows.
  - `commercial/web/src/Sales.tsx:Check` (lines 410-465): hides `Resume` while `mismatches > 0` without indicating which entry failed verification.
- **Reproducible steps**:
  1. Commit a purchase in an active organization.
  2. Simulate a corrupted or mismatched `sales_receipt_key.result` row for that entry (or a `sales_outbox` row marked `failed=1` by `verify_page()`).
  3. Run `POST /api/v1/sales/read` (`action="reconcile"`) and attempt `POST /api/v1/sales/write` (`action="resume"`).
- **Expected**: The owner should be able to identify the specific failed verification record, confirm or repair ledger integrity via a documented offline/console procedure, and resume operations safely.
- **Observed**: The organization remains frozen indefinitely (`409 conflict` on `resume`); no API endpoint, UI screen, or `commercial.admin` command inspects or resolves `sales_outbox.failed=1`.
- **Impact**: Total operational outage for the organization (POS, orders, loyalty, campaigns, incentives, and customer visits blocked) requiring raw SQLite intervention.
- **Scope**: Single organization (`sales_freeze` is organization-scoped).
- **Minimal reusable solution**: Return `failed_checks` explicitly in `sales_reports.check()` and display it in `Sales.tsx:Check`; add an offline console subcommand in `commercial/admin.py` (`inspect-sales-outbox` / `reverify-sales-outbox`) that runs `sales_reports.check()`, re-validates failed rows, and requires explicit confirmation plus backup verification before clearing a resolved entry.
- **Test criterion**: Unit test injects a failed outbox row, verifies `reconcile` reports `failed_checks=1`, `resume` refuses while unresolved, and the console recovery command re-verifies and unblocks `resume` only when ledger invariants hold (`errors == 0`).
- **Suggested branch**: `codex/sales-outbox-recovery`

### `AUDIT-02` (P1, `defect`): Pending `refund`/`void` requests become permanently unapprovable after the originating shift closes

- **Actor**: `cashier` (requester), `manager`/`owner`/`admin` (approver).
- **Evidence**:
  - `commercial/sales.py:Counter._decide` (lines 375-387): `_require(self.shift_id == request["shift_id"])`.
  - `commercial/sales.py:Counter.apply` (`Close`, lines 422-443): checks `pos_batch` (`active=1`), but does not check unresolved `sales_request` rows for the closing shift.
  - `commercial/web/src/Till.tsx:Decisions` (lines 674-715): renders Approve/Reject buttons without showing whether `request.shift_id` is still open.
- **Reproducible steps**:
  1. Cashier opens Shift S1, posts a purchase, and submits a `refund` or `void` request (`sales/write`, `action="request"`).
  2. Cashier closes Shift S1 before a manager approves the request.
  3. Cashier opens Shift S2 on the same register; manager opens `Sales -> Review` (`Decisions`) and clicks `Approve` on the S1 request.
- **Expected**: Either shift closure warns/blocks on unresolved cash-affecting requests, or `Decisions` clearly marks closed-shift requests as stale/non-approvable with a one-step reject-and-recreate guidance.
- **Observed**: `Approve` fails with an opaque `409 conflict` forever until the manager manually rejects the request and the cashier re-submits a new request in Shift S2.
- **Impact**: Delayed customer refunds across shift handovers and confusing `conflict` errors in `Decisions`.
- **Scope**: Branch register shifts using dual-control refunds/voids.
- **Minimal reusable solution**: Include `shift_open` (boolean) in `sales.py:view("requests")`, display a clear status badge and disable `Approve` (keeping `Reject` enabled) in `Till.tsx:Decisions` when `shift_open` is `false`, and add a pre-close open-request warning or count in `Sales.tsx` shift summary.
- **Test criterion**: Backend + E2E test opens a refund request in S1, closes S1, opens S2, confirms `requests` flags `shift_open=False`, `approve` returns `409`, and `reject` cleanly clears `open_requests`.
- **Suggested branch**: `codex/sales-shift-request-lifecycle`

### `AUDIT-03` (P1, `defect`): Unanswered or deactivated-worker credit attribution deadlocks incentive period closure

- **Actor**: `seller`/`cashier` (participant), `manager`/`owner` (independent reviewer), `admin`/`owner` (user editor).
- **Evidence**:
  - `commercial/incentive_rules.py:calculate` (lines 124-126): marks any sale `unresolved` when `c.mode == "pending"` or `any(proof["responses"].get(u) != "accept" for u in c.shares)`, adding it to `result["pending"]`.
  - `commercial/incentives.py:_change` (line 424): `close` requires `not result["pending"]`.
  - `commercial/order_rules.py:event` (lines 100-112): inserts `"review"` into `credit_inbox` only when `mode == "pending"` or `"dispute"` exists, never when a participant has not responded.
  - `commercial/orders.py:execute` (line 154) and `commercial/incentives.py:execute` (line 510): moving a worker to another branch (`users.branch_id`) or deactivating them (`active=0`) revokes access (`403`/`401`), while `commercial/store.py:update` performs no pre-check for open credit/incentive items.
- **Reproducible steps**:
  1. Publish an incentive period with worker W1 and post an attributed sale crediting W1 (`responses={}`).
  2. Before W1 clicks `accept` in `Orders`, deactivate W1 or reassign W1 to Branch 2 via `Users`.
  3. After period end, attempt `close` as an independent owner/manager.
- **Expected**: There is an audited independent settlement path for absent/departed workers without erasing their earned attribution, and unanswered items past period end surface to reviewers.
- **Observed**: `close` fails with `409 conflict` because the sale stays in `result["pending"]`; the item does not appear in `reviews` (`credit_inbox`); W1 cannot log in to accept; and the only workaround is `orders.correct` reassigning the sale away from W1 (to `collective` or `none`), destroying W1's credit.
- **Impact**: Permanent settlement deadlock for the branch period or forced forfeiture of a departed worker's legitimate attribution.
- **Scope**: Branches with both `orders` attribution and `team` incentives enabled.
- **Minimal reusable solution**: Add an audited independent-reviewer `accept_absent` (or `settle_unanswered`) action on `orders._review` gated to inactive/moved participants or after period end, surface unanswered sales from ended periods in `Incentives.tsx` with direct links to `Orders`, and show a non-blocking warning in `Resources.tsx` before moving/deactivating staff with open attribution or shifts.
- **Test criterion**: Backend test creates an attributed sale for W1, deactivates W1, verifies normal `close` refuses until independent settlement, verifies settlement preserves W1's credit and unblocks `close` with full audit trail.
- **Suggested branch**: `codex/incentive-pending-recovery`

### `AUDIT-04` (P1, `defect`): Portal-only customers (`invite` signup) lack a direct UI recovery path when they forget their password

- **Actor**: Customer enrolled via portal `invite` (`customer.digest IS NULL`), `manager`/`owner`/`admin`.
- **Evidence**:
  - `commercial/portal_auth.py:Auth._register` (lines 165-177): creates `customer` without a printed card digest (`digest` defaults to `NULL`).
  - `commercial/sales.py:Counter.apply` (`Activate`, lines 449-453): `activate` and `physical` require only `customer_id`, not a card code.
  - `commercial/web/src/Member.tsx` (lines 50-101): `pos.activate` and `pos.physical` buttons exist only inside `Summary`, which cannot be opened without typing a 32-hex `code`.
  - `commercial/web/src/Customers.tsx:Detail` (lines 460-570): exposes `edit`, `consent`, `issue`, `revoke`, `close`, `erase`, and owner private profile, but neither `activate` nor `physical`.
- **Reproducible steps**:
  1. Staff generates a branch portal `invite` (`Member.tsx`), and customer registers on the portal (no printed card exists).
  2. Customer forgets their portal password and visits the store to recover access.
  3. Manager looks up the customer by alias in `Customers`, sees no `activate` button, opens `Sales -> Member`, and is forced to enter a 32-hex `code` the customer does not have.
- **Expected**: After verifying the customer in person in `Customers -> Detail`, an authorized manager/owner/admin should be able to issue a one-time portal recovery code (`activate`) or 24h physical spending proof (`physical`) directly without fabricating a printed card first.
- **Observed**: Staff must issue a temporary card in `Customers`, copy its 32-hex code, switch to `Sales -> Member`, paste the code, run `activate`, and optionally return to `Customers` to revoke the temporary card.
- **Impact**: Operational dead end for digital-first customers or customers who lost both their phone and physical card.
- **Scope**: Installations with `customers`, `sales`, and `portal_origin` enabled.
- **Minimal reusable solution**: Add `activate` (when `session.portal`) and `physical` actions to `Customers.tsx:Detail` for active customers (`role != "cashier"` and `session.sales`), reusing the existing `POST /api/v1/sales/write` endpoint, `pos.verified` confirmation, and one-time QR modal.
- **Test criterion**: Playwright E2E test enrolls a customer via `invite`, logs out, opens `Customers -> Detail` as manager, issues `activate` directly without minting a card, and verifies the customer recovers portal access with the new code.
- **Suggested branch**: `codex/customer-portal-recovery-ui`

### `AUDIT-05` (P2, `defect`): Mistaken cross-branch `loyalty.link` has no `unlink` correction path

- **Actor**: `admin` or `owner`, affected customer.
- **Evidence**:
  - `commercial/loyalty.py:Loyalty.link` (lines 217-237) and `Loyalty.close` (lines 262-274).
  - `commercial/customers.py:execute` (lines 274-282).
  - `commercial/web/src/Member.tsx` (lines 112-155): accepts raw 32-hex `host_branch_id` and `host_customer_id` with no target alias preview.
- **Reproducible steps**:
  1. Share Branch B into Branch A's loyalty program.
  2. In `Member.tsx`, mistype a valid `host_customer_id` belonging to another member at Branch A and submit `link`.
  3. Attempt to undo the mistake without closing the Branch B customer record.
- **Expected**: Preview the host alias before confirming `link`, and provide an owner-audited `unlink` path when zero branch purchases have posted under the mistaken link.
- **Observed**: No `unlink` operation exists; closing the customer record is destructive (purges private profile, photo, consents, portal account) and records `loyalty_consent(action='close')` that permanently blocks that `member_id` from re-linking on Branch B.
- **Impact**: Unrecoverable cross-customer balance sharing from a single manual UUID paste error without destroying the customer record.
- **Scope**: Multi-branch organizations using shared loyalty programs.
- **Minimal reusable solution**: Add a read preview of host alias before `link` and an owner-only `unlink` action permitted when the branch link has zero `loyalty_purchase` or `loyalty_redemption` rows (preserving immutable consent history with `action='unlink'`).
- **Test criterion**: Unit test links `C2` to wrong host member, verifies `unlink` succeeds cleanly before any purchase, refuses after a purchase exists, and allows subsequent linking to the correct member.
- **Suggested branch**: `codex/loyalty-link-safeguards`

### `AUDIT-06` (P2, `defect`): Portal self-closure requests (`portal_request`) have no direct review action, benefit summary, or withdrawal path

- **Actor**: Customer (initiates portal `close`), `manager`/`owner`/`admin`.
- **Evidence**:
  - `commercial/portal_service.py:Portal.perform` (`Close`, lines 435-493): creates `portal_request` while leaving `customer.active=1` and `loyalty_link` intact for staff benefit review.
  - `commercial/portal_access.py:requests` (lines 46-57): returns only `customer_id`, `name`, `requested`.
  - `commercial/web/src/Till.tsx:Decisions` (lines 717-739): renders `pos.closures` as plain text with no button or link.
  - `commercial/migrations/005_portal.sql` (lines 56-61): trigger `portal_close` deletes `portal_request` only when `customer.active` becomes `0`.
- **Reproducible steps**:
  1. Customer closes their portal account (`Wallet -> Preferences -> Close`).
  2. Manager opens `Sales -> Review` (`Decisions`) and sees the closure request in `pos.closures`.
- **Expected**: Staff can see whether the customer still has unspent points, active coupons, or available campaign awards, and click directly to finalize closure (or cancel the request if the customer changes their mind in person).
- **Observed**: `pos.closures` shows only plain text (`name · id · timestamp`) with no actions; staff must manually navigate to `Customers`, search the alias, and run `close`; there is no cancel/reopen path if the customer decides to stay.
- **Impact**: Closure requests stall in `portal_request`, silently blocking card lookups, portal re-activation, and loyalty accrual.
- **Scope**: Installations with `portal_origin` enabled.
- **Minimal reusable solution**: Extend `portal_access.requests()` with non-PII counts (`available_points`, `active_coupons`, `available_awards`), add a confirmed "Finalize closure" action (reusing `customers.execute(Lifecycle(action="close"))`) in `Till.tsx:Decisions`, and evaluate an owner-only "Reopen on verified customer request" action.
- **Test criterion**: Backend + E2E test submits portal `close`, verifies summary counts appear in `Decisions`, finalizes closure directly, and confirms `portal_request` clears and `customer.active=0`.
- **Suggested branch**: `codex/portal-closure-review-workflow`

### `AUDIT-07` (P2, `defect`): Overlapping refund requests are not deduplicated and POS import conflicts block shift close with all-or-nothing exclusion

- **Actor**: `cashier`, `manager`/`owner`.
- **Evidence**:
  - `commercial/sales.py:Counter._request` and `_check_channels` (lines 325-363): checks only approved `void`/`refund` entries, ignoring pending `sales_request` rows.
  - `commercial/imports.py:execute` (lines 107-115) and `_advance` (lines 165-167): duplicate reference sets `status="conflict"` while keeping `active=1`; `resolve` marks the whole remaining batch `excluded` and clears `state["rows"] = []`.
  - `commercial/sales.py:Counter.apply` (`Close`, line 426): blocks shift close whenever `pos_batch.active=1` (`409 pending_import`).
  - `commercial/web/src/Imports.tsx` (lines 51-106, 210-220): does not auto-load `status` on mount and resets `batch` to `undefined` on any API error (`show(undefined)` at line 101).
- **Reproducible steps**:
  1. (Refunds) Submit two concurrent or repeated `refund` requests for the full amount of the same purchase before manager review; approve the first, then approve the second -> `409 conflict`.
  2. (Imports) Approve a 3-row POS batch where row 2 duplicates an existing reference; click `sync` until `status="conflict"`; cashier tries to close shift (`409 pending_import`); manager opens `Imports` (empty until clicking `Status`) and clicks `resolve` -> row 3 is discarded with no skipped-reference summary.
- **Expected**: Overlapping pending refund amounts are surfaced or blocked at request time; `Imports` loads active batch status automatically, preserves view on error, alerts managers on `conflict`, and records skipped references cleanly.
- **Observed**: Duplicate requests clutter `Decisions` and fail late; import conflicts stall shift close without notifying managers and lose remaining-row details on `resolve`.
- **Impact**: Register handover delays and extra reconciliation work.
- **Scope**: Branches using dual-control refunds or local POS batch imports.
- **Minimal reusable solution**: Include pending `sales_request` totals in `sales._check_channels` (or surface pending count per sale in `RequestForm`); auto-call `status` in `Imports.tsx` `useEffect`, remove `show(undefined)` from the error `catch`, surface active conflicted `pos_batch` registers in `Sales -> Review`, and retain `excluded_references` (without PII) in `pos_batch.state` on `resolve`.
- **Test criterion**: Unit tests verify overlapping refund requests are refused or capped at remaining unrequested amount, and `Imports` `resolve` preserves `excluded_references` while unblocking shift close.
- **Suggested branch**: `codex/sales-requests-and-import-recovery`

### `AUDIT-08` (P2, `defect`): Mobile order handoffs lack return reasons, seller alerts, deactivated-seller release, and persistent uncertain-outcome recovery

- **Actor**: `seller`, `cashier`, `manager`/`owner`.
- **Evidence**:
  - `commercial/orders.py:_apply` (`return`, lines 387-395): transitions `taken -> returned` with no reason field.
  - `commercial/orders.py:convert` (lines 461-466): requires `users.active=1 AND presale=1 AND branch_id=?` for `row["creator"]`; `cancel` (line 369) forbids `cashier`.
  - `commercial/web/src/Orders.tsx` (lines 89-99): uses in-memory `useWrite` (`api.ts:183`) rather than persistent `localStorage` uncertain-outcome tracking (`salesApi.ts:useOperation`).
- **Reproducible steps**:
  1. Seller creates and sends an order; cashier claims it (`taken`).
  2. (a) Cashier clicks `return`: seller gets no reason and no notification until manually refreshing `Orders`.
  3. (b) Alternatively, admin deactivates the seller while the order is `taken`: cashier tries to convert the purchase -> `403 forbidden`, and cashier has no `cancel` button.
- **Expected**: Cashier can select a closed return reason visible to the seller; orders whose creator was deactivated can be cleanly cancelled/converted under clear rules; lost responses guide the operator to check order state before retrying.
- **Observed**: Silent returns without context and stranded `taken` orders when a seller is deactivated mid-handoff.
- **Impact**: Counter delays and confusion between floor sellers and cashiers.
- **Scope**: Branches with `order_policy.orders = true`.
- **Minimal reusable solution**: Add optional closed `return_reason` (`price`, `stock`, `customer_id`, `changed_mind`, `other`) to `orders.Command`, auto-cancel open `draft`/`sent` orders or allow shift-holder `release` with explicit `creator_inactive` message, and show an explicit "Check order list before retrying" hint on `unavailable` in `Orders.tsx`.
- **Test criterion**: Unit tests verify `return` persists `return_reason` in `order_event`, and a deactivated seller's order surfaces a deterministic recovery action without stranding checkout.
- **Suggested branch**: `codex/mobile-orders-handoff-ux`

### `AUDIT-09` (P2, `defect`): Team and incentives UI lacks pending-work summaries, skips confirmation on `deliver`/`reverse`, and revokes active shift goals on password-only user edits

- **Actor**: `cashier`, `seller`, `manager`, `owner`, `admin`.
- **Evidence**:
  - `commercial/incentives.py:execute` (`list`, lines 540-558): returns only `{id, name, start}` per plan (no status, no pending appeal/shift/order/opt-in counts).
  - `commercial/web/src/Incentives.tsx` (lines 480-500): `approve`, `deliver`, `expire`, and `reverse` fire immediately without `window.confirm()`, `reverse` hardcodes `reason: "return"`, and `deliver` creates no worker receipt/confirmation.
  - `commercial/web/src/Team.tsx` (lines 161-177): requires typing/pasting a 32-hex `sale` ID to claim a shift sale.
  - `commercial/migrations/009_team.sql` (lines 19-23): `CREATE TRIGGER team_revoke AFTER UPDATE ON users` fires on every column update (including password reset), revoking open-shift `team_goal` rows (`revoked=1`).
- **Reproducible steps**:
  1. Manager offers a shift goal (`team.py`) and cashier accepts it.
  2. Admin resets the cashier's password via `Users -> Edit` (`EditUser` without changing role, branch, or `active`).
  3. Cashier logs back in: their open shift goal is now `revoked=1` with no notice.
  4. Separately, in `Incentives.tsx`, an independent reviewer accidentally clicks `reverse` on a delivered benefit -> executes immediately with hardcoded `reason: "return"` and no confirmation dialog.
- **Expected**: Plan lists show status and actor-scoped pending counters; destructive/irreversible benefit actions (`deliver`, `reverse`, `expire`) require explicit confirmation and reason selection; password-only resets do not silently destroy active shift goals (or explicitly warn the admin).
- **Observed**: Single-click benefit reversal with hardcoded reason, hidden pending reviews across plans, manual 32-hex sale-ID entry, and silent goal revocation on any `users` update.
- **Impact**: Accidental benefit reversals, missed employee appeals/redemptions, and surprise loss of shift-goal progress.
- **Scope**: Branches with `Settings.team = true`.
- **Minimal reusable solution**: Add `status` and actor-scoped pending counts to `incentives.list`; add confirmation modal + reason selector to `Incentives.tsx` benefit actions; narrow `team_revoke` in a forward migration to `WHEN OLD.active!=NEW.active OR OLD.branch_id IS NOT NEW.branch_id OR OLD.role!=NEW.role OR OLD.presale!=NEW.presale`; optionally provide a read-only picker of unclaimed current-shift sales in `Team.tsx`.
- **Test criterion**: Unit test confirms password reset preserves open-shift `team_goal` while deactivation/branch-change revokes it; E2E test confirms `deliver`/`reverse` require confirmation and selectable reason.
- **Suggested branch**: `codex/team-incentives-operability`

### `AUDIT-10` (P3, `optional_improvement`): Missing proactive local visibility for expiring loyalty points/coupons, low reward stock, and unaccepted `credit_inbox` items

- **Actor**: Customer (portal), `owner`/`manager`, `seller`/`cashier`.
- **Evidence**:
  - `commercial/portal_service.py:_view` (lines 270-310) & `commercial/web/src/portal/Wallet.tsx` (lines 419-425): `next_expiry` appears only as a single line inside the overview card; no top alert banner when points or coupons expire within 7 days.
  - `commercial/loyalty.py:account` & `commercial/web/src/Program.tsx`: no low-stock warning when shared `loyalty_inventory` nears `reward.stock`.
  - `commercial/order_rules.py:event` (lines 100-112) & `commercial/web/src/Orders.tsx` (lines 333-341): `credit_inbox` retains all historical attributed sales per participant even after `accept`, rendering up to 50 indistinguishable `"History · <sale_id>"` buttons.
- **Impact**: Missed point/coupon redemptions, unexpected zero-stock at the counter, and noisy `Orders` attribution lists.
- **Minimal reusable solution**: Highlight `<7 day` expiry in `Wallet.tsx` (strictly local, no unsolicited external send), badge low/zero stock in `Program.tsx` and `Campaigns.tsx`, and filter or label `pending_response` vs `accepted` entries in `credit_inbox` / `Orders.tsx`.
- **Test criterion**: E2E test confirms `<7 day` expiry banner renders in portal and `Orders.tsx` separates pending credit responses from already-accepted sales.
- **Suggested branch**: `codex/loyalty-and-inbox-clarity`

### `AUDIT-11` (P3, `optional_improvement`): Staff UI raw-ID labels, missing pending tab badges, and unguarded `cents()` parsing

- **Actor**: `owner`, `manager`, `admin`, `cashier`, `seller`.
- **Evidence**:
  - `commercial/staff_chat.py` (lines 446, 591) & `commercial/web/src/StaffChat.tsx:419`: `choices` for campaigns and incentive periods return bare 32-hex IDs without names.
  - `commercial/web/src/Sales.tsx` (lines 108-127): `Review` and `Orders` tabs display no count badge when `sales_request`, `portal_request`, or `credit_inbox` items need attention.
  - `commercial/web/src/Incentives.tsx` (lines 314, 319, 375, 429, 482), `Team.tsx` (lines 78, 94), `Orders.tsx` (lines 250, 260), `Till.tsx:Decisions` (line 704): render raw 32-hex user IDs instead of usernames (unlike `store.py:page("audit")`, which already resolves `actor_name`).
  - `commercial/web/src/SalesReports.tsx:270` and `commercial/web/src/Program.tsx:221`: call `cents()` directly in `onSubmit` without catching `Error("invalid_input")` (HTML `pattern` normally guards input, but programmatic or locale edge cases would throw unhandled).
- **Impact**: Higher cognitive load and copy-paste friction for store operators.
- **Minimal reusable solution**: Return `{id, name}` tuples or a `labels` map for `StaffChat` choices and staff user IDs (strictly within the authorized org/branch scope, never exposing customer PII), surface lightweight pending counts in `sales.overview`, and wrap `cents()` calls in `try/catch` with `ErrorNotice`.
- **Test criterion**: Unit + E2E tests confirm `StaffChat` choices show names alongside IDs and invalid decimal input surfaces `invalid_input` cleanly instead of an unhandled console error.
- **Suggested branch**: `codex/staff-ui-labels-and-badges`

## 5. Verified Deliberate Decisions and Confirmed Security Boundaries

The following behaviors were audited and confirmed as **deliberate, healthy design choices** (`deliberate_decision`), not defects:

1. **Physical Security vs. Commercial Isolation**: Grep and code inspection across `frigate/security_alerts/*.py` and `commercial/**/*.py` confirm zero cross-imports, zero shared SQLite databases, zero Frigate reads of customer/employee/reward tables, and zero camera snapshot/face/biometric reads in Commercial. The sole cross-system interface (`commercial/mqtt.py`) is an owner-authorized, read-only MQTT 5 subscriber projecting only `{camera, track_id, frame_time, false_positive, current_zones, event_type}` for `label == "person"`.
2. **Labor vs. Commercial Separation**: `team.py` and `incentives.py` never read `customer_private_profile`, never send external messages via customer channels, never publish peer metrics without explicit voluntary `share`, and block `admin`, customers, and NVR principals (`403`).
3. **Incentive Calculation Guardrails (`docs/commercial-platform/team-incentives.md`)**:
   - Using `max()` across `snapshots` for staff catalog points (`incentives.py:217`) is deliberate so already-earned points are not clawed back on later downward adjustments.
   - Resolving an employee appeal (`incentives.py:394`) intentionally does not mutate `sales_entry` directly; corrections flow through source attribution or declared shift spans.
   - Strict `_independent` separation of duties (`incentives.py:165`) intentionally prevents proposers, cashiers, order creators, and credit approvers from settling their own incentive statements. (Small single-owner/single-manager shops should keep `team` disabled or designate an independent owner account that does not operate the till.)
4. **No Retail SKU Inventory in POS/Orders**: `orders.py` and `sales.py` intentionally track only optional branch SKU price lists and discount caps, leaving SKU warehouse inventory out of scope; stock tracking exists specifically for `loyalty_inventory` (shared with `campaign_award`) and `incentive_rules.Benefit.stock`.
5. **No Bulk Marketing Send from Intelligence Briefs**: `Intelligence.tsx` (`brief.draft`) intentionally provides a copyable local text draft without any automated broadcast capability.
6. **Staff Session Revocation on Account Edits**: `commercial/store.py:Store.update` (lines 216-225) immediately deletes all `sessions` and `commands` rows whenever a `users` record is modified or deactivated, and `Store.session` re-checks `u.active=1` on every request.
7. **Portal Logout and Re-Login Hygiene**: `portal_service.py` and `portal_auth.py` revoke `present`/`authorize` codes, titular photo grants, pending contact challenges, and session-bound Web Push subscriptions on logout/recovery, while `main.tsx` clears `staff.read.*` from `sessionStorage` on staff logout.

## 6. Owner-Approved Remediation Ledger and Final Serial Validation

Following explicit owner authorization to resolve all P1 defects and additional P2/P3 findings on stacked single-purpose branches without modifying `codex/product-quality` (`bb2031cf8d9fe9dfe16775750bd7bf560f6842d9`), every item `AUDIT-01` through `AUDIT-11` was implemented, tested, and verified in order:

| ID | Priority | Status | Branch | Verified Commit SHA | Summary of Verification |
| --- | --- | --- | --- | --- | --- |
| `AUDIT-01` | P1 | **Resolved** | `codex/sales-outbox-recovery` | `ef63247caeade13d79d825089966feceb5547894` | `inspect-sales-outbox` / `reverify-sales-outbox` fail-closed CLI + `failed_checks` UI; 27/27 tests |
| `AUDIT-02` | P1 | **Resolved** | `codex/sales-shift-request-lifecycle` | `767b611ea1dee9a67349e13fe1067f47e314652c` | `open_shift_requests` warning, `shift_open` flag, `409 shift_closed`, disabled Approve in `Decisions`; 25/25 tests |
| `AUDIT-03` | P1 | **Resolved** | `codex/incentive-pending-recovery` | `65e7dfcfff94e646f78464f8154c44a92cb4380c` | Audited `orders.settle` (`inactive_staff`/`transferred_staff`/`period_ended`), `pending_details` + direct link to `Orders`, `Resources.tsx` warning; 54/54 tests |
| `AUDIT-04` | P1 | **Resolved** | `codex/customer-portal-recovery-ui` | `a9621ead37c20383b474881d637f3781f3668e5e` | Direct `activate`/`physical` actions in `Customers.tsx:Detail` + `closure_requested` flag; 14/14 BE + 3/3 E2E |
| `AUDIT-05` | P2 | **Resolved** | `codex/loyalty-link-safeguards` | `d885890fdeeda1052cb0d284b173b1887ba3a9f6` | `link_preview` host alias preview + owner `unlink` when zero branch loyalty activity exists + `can_unlink`; 25/25 tests |
| `AUDIT-06` | P2 | **Resolved** | `codex/portal-closure-review-workflow` | `f6fefb84f94e2e2e6f22d0c258abdce5631ad802` | `portal_access.requests` benefit counts (`available_points`/`active_coupons`/`available_awards`), direct finalize, owner `reopen_closure`; 31/31 BE + 3/3 E2E |
| `AUDIT-07` | P2 | **Resolved** | `codex/sales-requests-and-import-recovery` | `2117963b4939608fe134551dab14d25e1d5cb182` | `pending_requests`/`pending_refund_amount` in `history`, `target_pending_count` + `import_alerts` in `requests`, `conflict_reference`/`excluded_references` in `imports.py`, auto-status `Imports.tsx`; 25/25 tests |
| `AUDIT-08` | P2 | **Resolved** | `codex/mobile-orders-handoff-ux` | `8927ce290d7045dc459bb6d9cdac528f72039ea8` | Closed `return_reason` + seller returned banner, `creator_active` + `409 creator_inactive` + safe `cancel`, uncertain-outcome recovery hint in `Orders.tsx`; 47/47 tests |
| `AUDIT-09` | P2 | **Resolved** | `codex/team-incentives-operability` | `1d7f5ea9af287b458a81ff9a6c3d70417c708c14` | Actor-scoped `status` + pending counters in `incentives.list`, confirmations + selectable reversal reason in `Incentives.tsx`, migration `021_team_revoke_guard.sql` (schema `21`), unclaimed shift-sale picker in `Team.tsx`; 26/26 new + 90/90 regression tests |
| `AUDIT-10` + `AUDIT-11` | P3 | **Resolved** | `codex/loyalty-inbox-and-ui-clarity` | `3c2593951b8a28def61d19d503b5b400e0668256` (code) + `2b1db2b9309f574f1c5456dea18f0e1813fbc51c` (E2E) | Local `<7d` portal expiry banner via server `as_of`, reward low/zero stock alerts in `Program.tsx` and `Campaigns.tsx`, pending vs responded separation in `Orders.tsx`, readable `StaffChat` `choice_labels`, org-scoped `staff_names` across staff review views, `Review`/`Orders` tab badges in `Sales.tsx`, safe `cents()` handling across all forms; 28/28 new tests |

### Final Serial Validation Results (Tip of `codex/loyalty-inbox-and-ui-clarity`, Schema `21`)

- **Backend unit and integration suite**: `python -u -m unittest discover -s commercial/tests` -> **380 / 380 OK** (`369.68s`, zero failures, zero errors).
- **Static checks**: `ruff check commercial/` (0 errors), `ruff format --check commercial/` (122 files formatted), `mypy --strict commercial` (0 issues across 122 source files), `git diff --check` (0 errors), zero em dashes.
- **Frontend build and lint** (`commercial/web`): `npm run i18n:check` (0), `npm run lint` (ESLint + Prettier 0), `npm run build` (`tsc --noEmit` + Vite staff and portal bundles 0).
- **Playwright E2E suite** (`commercial/web`): `npm run e2e` -> **90 / 90 passed** across `desktop`, `tablet`, and `mobile` (`2.2m`, zero failures).
- **Reproducible packaging and isolated rehearsal**: `commercial/deployment/package.py` produced identical SHA-256 across two consecutive builds (`d5db56903af9510b15f18ba483e278492100c94fe213ca57e4b4fc5609335164`); isolated extraction rehearsal (`commercial/deployment/rehearse.py` with `COMMERCIAL_PREVIOUS` at schema `20` commit `8fb2aa9de`) passed **2 / 2 OK** (`test_previous_reader` schema `20 -> 21` upgrade, older-binary rejection, and pre-upgrade rollback; `test_recovery` dual-origin assets, `/sw.js` headers, backup `0.047s`, restore `0.031s`, `PRAGMA user_version = 21`, integrity and foreign-key checks).
- **Integration posture**: `codex/product-quality` (`bb2031cf8d9fe9dfe16775750bd7bf560f6842d9`) remains untouched; no push, remote merge, or external send was performed.
