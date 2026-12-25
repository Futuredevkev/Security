# Customer campaigns

| Requirement | Authority and extension | Evidence target | Withdrawal |
| --- | --- | --- | --- |
| Direct or mobile checkout | Sales journal -> branch net receipts -> private score | Same result through either path, two operators | Stop approving |
| Shared stock | Owner -> immutable draft -> simulation -> approval -> close under SQLite writer | Race, rollback, repeat, reconciliation | Pause, resolve outstanding awards |
| Voluntary competition | Portal session -> local membership -> separate alias ranks | Withdrawal and minimum cohort | Leave or revoke segmentation |
| Receipt and review | Award -> delivery proof -> single receipt -> independent review | Late return, restored freeze | Append decision |

Security question -> authorized tools -> response and example -> evaluation -> rollback remain independent.
No employee reads, new dependencies, recurring processes or inference.
Target p95/p99 under 250/1000 ms for checkout and queue and 1000/2000 ms for ranking.

## Installation and permissions

Use the offline commercial package, locked requirements, private origin,
storage reserve, time zone, currency and independent backup from
[foundation](foundation.md), [sales](sales.md) and [portal](portal.md).
Upgrade both bundles and run the normal startup migration once. Schema 012
adds only commercial tables, constraints, triggers and lookup indexes.
A fresh upgrade starts with no editions, jobs, stock claims or enrollments.
Every operation here is for a private synthetic rehearsal. No outreach,
cash value, compensation, camera access or field approval is implied.

| Actor | Route and actions |
| --- | --- |
| Owner | Sales and loyalty > Campaigns. Configure limits and drafts, simulate, approve, pause, resume, review, close, issue, deliver, correct and resolve |
| Branch manager | Review branch results and claims, confirm delivery with customer proof and record review. Cannot approve, issue or reverse |
| Ordinary admin | Existing program administration only. No campaign endpoint |
| Cashier and seller | Existing purchase and presale controls only. Ask the manager for a campaign delivery |
| Member | Own portal session. Read conditions and personal progress, join or leave an alias board, request review, present proof and check receipt |

Staff POST /api/v1/sales/campaigns uses session, Origin, CSRF, branch,
action and UUID Idempotency-Key. Read list, then use the edition ID and
current version on each command. Use a fresh key for a new intention.
The writer checks role and current assignment before replay. Only durable
identifiers and closure time are cached. On transport failure retry unchanged
or refresh and review before continuing. Simulation detail is calculated
again on a fresh simulation. The portal accepts participate, withdraw and
claim through its own /api/v1/account endpoint and derives the member from
the session. Never put proof, names, contact details or personal notes in
campaign titles, fixtures or review evidence.

## Owner rehearsal

1. Rehearse the direct and assisted purchases in [stage 01](implementation-sequence.md).
   Publish a program with a stable reward reference, positive lifetime
   stock and expiry in days. Program spending continues to require its
   existing points and authorization. Campaign gifts use that same inventory
   and the approved reward tier and validity. A coupon gift has its own
   one-use proof. Never redeem the same gift through the points workflow.
2. In the selected branch set limits for future approvals. A prohibition
   at organization, business or branch wins. Inherit leaves a level unset.
   Allow permits the owner to approve an edition. A denial shows the
   controlling level. No grant at a register can expand a branch campaign.
   Restrictions leave accepted editions and issued entitlements intact.
   Pause each active edition to stop further qualifying receipts.
3. Choose a local start and inclusive last day within 366 days. Use seven
   days, the end of the month or year, or exact custom dates. Select a metric
   and optional audience. With no prizes this is a progress tracker.
   With optional standings off the portal shows only personal information.
   Use integer minor units for spend, averages, unit costs and budget.
   The unit cost is a planning charge independent of a reward's points price.
4. Try two tiers in priority order, Top 3 then Top 10, each costing 10,
   budget 40, cap 1. Simulate scores 8,6,5,5,1. With ten units available
   the first four win once and nothing remains. With three units the
   tied pair cannot fit. Only the first two win and one unit remains.
   Competition ranks skip places after ties. Each tier stops at the first
   unaffordable eligible group. Subsequent tiers apply their own conditions
   and remaining caps. Cap 2 permits the first three places to stack.
   Each member can receive each tier once per edition. Fixture scores
   assume tier eligibility. The adjacent journal simulation evaluates real
   tier rules over the selected period in the synthetic store.
5. Approve the immutable draft after checking conflicts. Copy to editor
   for a new edition. Approvals pin the program revision. Live stock cuts
   and reward removal still constrain awards. No historical backfill.
   Only purchases after approval and outside paused sequence intervals
   qualify. A pending order has no commercial value until posting.
6. Review provisional results, then close after the last day plus the
   configured local return window. If paused resume to settle. Review
   after closing to see final assignments. Manual issue requires an
   additional owner confirmation per earned award. Automatic issue makes
   it available immediately. Both reserve inventory at close. Expiry runs
   from close. A host hold blocks approval, close, issue and delivery.
7. Ask a separate manager to compare the award ID and one-use code in
   the synthetic wallet, then confirm delivery once. Refresh the wallet
   and compare receipt IDs. No delivery is assumed from assignment alone.
   A customer can request review. Select a reason and use the review
   button for that claimant. The portal shows completion without staff
   identity or internal evidence. A duplicate open claim is coalesced.
8. Compare actual receipts, tender returns and independent stock evidence
   before resolving a warning. Nearby identified tickets within 120
   seconds are review leads only. Check the existing order history for
   retries, duplicate references, self-purchase declarations, credit
   disputes and changes. Never infer staff identity from a membership.
   Keep an independent reviewer for conflicts. The owner may release an
   expired or disputed undelivered reservation once with a reason.
   Delivered receipts and original budget decisions remain historical.
   Record reconciliation for late changes. No automatic debt or reissue.

| Synthetic business | Suggested configuration |
| --- | --- |
| Kiosk | Direct anonymous sales, all campaigns off |
| Clothing | Assisted sale, Top 3 and Top 10 with cap one |
| Furniture | Net spend goal, return window and manual delivery |
| Restaurant | Community purchase-day target, no public ranking |
| Self-service | Valid posted identified receipts only, individual streak |

## Calculations and privacy

The sales journal is authoritative. campaign_rules.py groups retained
purchases by branch membership and currency. Amount less cumulative approved
refunds determines net spend. A fully reversed receipt disappears before
close. Frequency counts retained receipts. Average floors net minor units
per retained receipt after the sample minimum. Days use distinct posted
local dates and streaks use the longest consecutive run. Visits and
unposted intentions never count. Referrals require an actual referral
movement on a retained qualifying purchase. A community threshold sums
eligible scores. A personal goal compares each score. Birthday uses an
optional month matching the receipt. Returning members need previous
retained activity followed by at least 90 days before the period.
Membership, segmentation and visit permission are independent. Only
current active local links with segmentation participate in scoring.
The host owns shared inventory. Linked branches do not pool standings.

campaigns.py evaluates live scores on demand, outside checkout. The
close transaction freezes scores, ranks, eligible sets, starting stock,
allocation and shortages together with reservations. Review replays
the allocator on frozen inputs and separately compares current scores.
The staff UI shows the first 100 ranked entries, up to 50 split signals
and open claims each, and the latest 100 events. Review regularly.
campaign_portal.py returns no staff result objects. Only participants see
a separate ranking among current opt-ins with random per-edition aliases,
at least five participants, no scores or real names. Withdrawal removes
the alias. Segmentation withdrawal removes all local aliases and hides
scores. Refresh to see changes. Existing awards survive. No contact is
authorized. Portal closure and erasure follow the existing procedures.
Restrict backups as sensitive even after unlinking.

## Recovery and extensions

Check available space before large simulations. The scope, sequence,
alias, award, event and policy indexes add storage and write work at
campaign transitions. No new sales index or per-sale ranking job.
The portal and staff review compute on demand under SQLite transactions.
Long periods, many simultaneous editions, high ticket density and large
tie groups can delay reads and contend with writers. Pause intake and
retry a busy operation with the original key. The receipt lookup remains
independent of the campaign projection. Reconcile after each close and
periodically against the journal and host inventory. There is no scheduler.

Restore to a new path. Access sessions are revoked, alias participation
clears, outstanding proofs rotate and the sales freeze blocks writes.
Compare independent post-snapshot receipts, claims, returns and deliveries
before owner resume. An old snapshot alone cannot reveal later activity.
Retain immutable economic history under the existing protected retention
procedure. Remove disposable rehearsal copies as a unit. To retire, block
new approvals, pause, settle and retain the upgraded database. A binary
downgrade requires a matching earlier backup and independent reconciliation.

Keep employee incentives on separate accounts, policies, access and
evidence. Reuse only pure calculations with identical semantics. A future
commercial question may read authorized remaining budget with source,
edition, date and provisional state. Never expose staff rankings through
the portal or allow an assistant to choose winners. Security providers,
classifiers and sensor contracts are unchanged.

## Local measurements

Windows, CPython 3.11.18, Node 24.16.0, Ruff 0.17.8, mypy 2.5.0,
Vite 8.4.4. Use an empty Python 3.11 environment and install the existing
commercial/requirements-test.txt, Ruff and mypy. The initial offline tool
cache lacked the requested Ruff distribution. Dependencies were installed
in a disposable worktree environment. No manifest or lock changes.

Run python -m commercial.tests.order_load. For the baseline extract
commercial from 6a3397700d4ace467ddd45447184be3b558233a8 into a disposable
directory with git archive. Copy only the new commercial/tests/order_load.py
and run the same command there. Both runs used 50 queued orders, two
independent sessions, 50 calls per session per operation and inclusive
quantiles in milliseconds. Checkout and queue used two cashiers. Rankings
used two owner sessions. Profiles include synthetic day aggregates and one
synthetic journal row per member. Ranking rows intentionally tie.
These are separate operation phases, not simultaneous mixed throughput.

| Profiles | Operation | Parent p95 / p99 | Current p95 / p99 |
| --- | --- | --- | --- |
| 100 | Open till overview | 23.52 / 48.98 | 20.85 / 37.06 |
| 100 | Post purchase | 25.11 / 27.89 | 25.02 / 27.51 |
| 100 | Queue | 18.90 / 22.20 | 12.85 / 15.26 |
| 100 | Private report | 33.72 / 34.65 | 29.02 / 32.98 |
| 100 | Campaign review | unavailable | 29.43 / 45.83 |
| 1,000 | Open till overview | 24.64 / 29.06 | 17.60 / 18.54 |
| 1,000 | Post purchase | 28.92 / 48.53 | 22.39 / 26.34 |
| 1,000 | Queue | 18.51 / 22.98 | 13.19 / 18.85 |
| 1,000 | Private report | 40.91 / 43.54 | 29.50 / 30.58 |
| 1,000 | Campaign review | unavailable | 38.92 / 44.40 |
| 10,000 | Open till overview | 26.13 / 31.39 | 19.31 / 23.52 |
| 10,000 | Post purchase | 34.26 / 50.03 | 23.78 / 25.43 |
| 10,000 | Queue | 20.65 / 44.53 | 13.51 / 15.25 |
| 10,000 | Private report | 79.42 / 95.56 | 68.99 / 80.18 |
| 10,000 | Campaign review | unavailable | 337.16 / 386.82 |

No saturation observed within this range. Do not infer a speedup or a
production minimum from a local rehearsal. The last row includes a full
provisional ranking response. This is the principal scaling risk.
The test does not measure mass issuance, physical tills, network latency
or sustained traffic. A preceding run at 10,000 produced campaign
p95/p99 of 440.90/469.25 ms. Both runs met the declared targets.

## Verification record

| Case | Reproduction and evidence |
| --- | --- |
| H1 | test_campaigns and test_orders exercise anonymous posting, branch and organization separation with matching names, role revocation and a blocked parent policy |
| H2 | test_campaign_stock uses the two-line assisted purchase, mixed tenders and one 100000 score. test_atomic covers hold, interrupted attribution, retry and independent receipt lookup. The order browser test covers lost acknowledgement |
| H5 | test_limits calculates overlap, tied third and budget exhaustion. test_aliases checks minimum group, suppressed fields and independent revocation. test_shared_scope_and_withdrawal separates linked branches. test_portal_and_close reopens the service, checks replay and races two deliveries. test_campaign_stock races two campaigns for one unit |
| H6 | Same tests inject failure at reservation and after delivery update, restore pending proofs under freeze, enforce hold, reconcile a late 25000 return and correct the unused award. test_db upgrades each earlier schema twice |
| H7 | Measurements above. Sales chunk 26.71 kB, 7.95 kB gzip. Lazy campaign chunk 7.77 kB, 2.91 kB gzip. Portal script 352.44 kB, 112.63 kB gzip |
| H8 | Owner and wallet walkthroughs above. Separate Chromium staff and customer origins share a disposable SQLite store through ASGI for the manager delivery. The fixture advances only the owner close clock following a synthetic claim. Production claims never close a campaign |

At runtime revision 33a69ed131047196c5e3c0a6f35565c4c146de42 the complete
commercial discovery passed 131 tests. The additional isolation test and
fresh staff application replay were then run with the five campaign tests.
Ruff check and format --check commercial passed. python -m mypy --strict
--follow-imports=silent commercial passed on 72 files. In commercial/web
run npm ci --no-audit --no-fund, npm run lint, npm run i18n:check and
npm run build. Both production bundles built. All 24 selected Chromium
cases passed at 375, 820 and 1366 pixels, including keyboard, English,
Uruguayan Spanish, dark, light, contrast, layout and focus assertions.

    npm run e2e -- --workers=2 --timeout=90000 --grep "campaigns:|independent customer|orders:|sales:"

Run python -m commercial.deployment.package . rehearsal.zip and
python -m zipfile -t rehearsal.zip. Extract into an empty private path,
copy commercial/deployment/rehearse.py there and run python -m rehearse.
The unsigned package passed staff and portal startup, backup and restore
with 1011712 bytes in the synthetic store and about 47 ms each for copy
and restore. No field devices, production data, real delivery, screen
reader, payment, real inference or external messages.

The first fixture used a conflicting parameter name. Later the load
generator reused sequence numbers between batches and the isolation
fixture chose a PATCH helper for a POST route. Corrected each harness
and repeated the affected checks. Strict typing required explicit map
types. Prettier and the package input comparison detected line ending
differences in the local JSON and bridge files. Normalized to committed
LF and repeated lint, archive comparison and rehearsal successfully.

The unchanged NVR tree reproduced the parent 20 errors in 49 files with
node web/e2e/scripts/lint-specs.mjs. All 93 directed Linux tests in the
stage 01 command passed again using the existing image with networking
and health checks off, temporary filesystems, the Makefile version and
Keras applications preloaded. No image build, full NVR suite, new Frigate
endpoint, generated specification or WebSocket topic.
