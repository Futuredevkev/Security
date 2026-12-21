# Local platform integration

Base e78ce5547eb04a1d4e1ac97a3f32931429220e1c. This plan precedes measurements
on the laptop. Use synthetic traffic only. No production activation.

## Ownership and acceptance map

Keep the existing flow. The proposed changes test the import boundaries,
remove redundant work from campaign reads and check optional installation.
No new service, shared store or authority.

|Requirement|Current flow and owner|Check and failure response|Withdrawal|
|---|---|---|---|
|01 orders and receipts|Orders and register -> sales/orders -> orders and sales_entry under staff session and branch grant|test_orders and test_sales cover replay, split and dispute. Freeze on failed independent verification|Disable order rules, retain receipts|
|02 customer awards|Campaigns -> sales/campaigns -> campaigns and campaign_rules -> local loyalty links, ticket ledger and audit|Owner or authorized branch manager. Compare full scores, ties, consent, shortage and contention with test_campaigns and order_load|Pause edition. Preserve claims and grants|
|03 team|Team -> team/incentives -> versioned incentive events|test_incentives checks opportunity, 60/40, late returns and independent approval. Missing evidence stays pending|Disable rehearsal and retain decisions|
|04 inference|Both planners -> local_ai admission and typed plan -> distinct grant checks|test_local_ai checks refusal, saturation and fallback|Leave selector unbound|
|05 security, A03/04/08/09/10|Chat -> admin chat/security -> authorized events, recordings, statistics and optional station snapshots -> verified rows|test_security_chat and review-lab. Missing or stale inputs remain unknown|Remove station bindings and pause reviews|
|06 staff, A01/02/05/06/07|StaffChat -> sales/ask -> staff_chat -> scoped sales reports and Insights buckets -> verified answer|test_staff_chat, test_forecast and admin.spec. Deny revoked scopes and suppress incomplete weeks|Owner pauses projections|
|07 supervised review|Admin correction -> security-alerts/learning -> StateLab reviews and journal -> separate evaluation -> approval -> lab pointer|test_learning and review-lab check rejected models, restart, pause and withdrawal|Roll back the pointer or purge the view|

## Measurement contract

Use Python 3.11, local SQLite, two authenticated sessions, 50 calls per
session and operation, 100/1000/10000 synthetic profiles, 50 queued drafts.
Keep the existing purchase and queue p95 below 250 ms and p99 below
1000 ms. Use the same target for ranking. Full administrative review
returns the complete score and rank maps and writes an audit entry.
Budget 750 ms p95 and 1500 ms p99 for that operation, zero wrong decisions
or failed requests. Keep a peak working set below 512 MiB for the harness.
Measure inclusive warm distribution p50/p95/p99 with setup excluded.
Compare parent and candidate on the same machine at rest and with the
same combined load. Record errors and contention separately. Preserve the
existing six recording gates, 1 ms maximum offset and zero discrepancies.
Use a five-second local opening budget for the compiled register on synthetic
data. A staging result does not establish real operator capacity.

## Installation and authority checks

|Installation|Boundary and test|
|---|---|
|Camera only|A fresh interpreter blocks both optional packages before importing FastAPI. The parent failed importing the console. The candidate omits that router and UI grant and answers absent. Run test_optional_installation offline.|
|Camera and sensors|test_sensor_console checks site-specific roles, signed intake, simulation and incident recovery. Only the installed console supplies station data.|
|Commerce only|Run unittest discovery under commercial/tests with commercial/requirements-test.txt. OrderArchitecture traverses runtime imports including Insights and function-local imports. The parent had a service, portal_access, db cycle. Both entry points now share the refusal type from the package root.|
|Independent assistants|test_security_chat and test_staff_chat use separate identities, stores, tool catalogs and revocation. local_ai is the shared stateless contract. No cross-domain session or data API.|
|Combined|adaptive_replay runs separate synthetic stores, worker and recorder under fixed quotas. The NVR never opens a commercial database.|
|Optional AI disabled|test_local_ai, test_local_selector, the register and security reference banks use deterministic results with unbound selectors. OpenVINO object detection in the recorder trial is a separate workload.|

The isolated Docker regression ran 458 tests including classification, media,
proxy, WebSocket permissions and queues, security, sensor and learning tests.
The commercial discovery run passed 175 tests before the extra withdrawal
case. Both reference banks passed all 40 checks each. Security p50/p95/p99
were 26.23/74.80/132.56 ms and staff 66.73/116.66/172.74 ms. These are
whole deterministic requests with evidence and refusal assertions. No token
stream or generative model accuracy is implied. No new runtime dependency,
schema, topic or permission. Revert the optional import guard only with the
sensor package installed. The refusal remains importable from service.
