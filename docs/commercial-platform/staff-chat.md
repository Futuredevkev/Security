# Staff questions

## Design and acceptance matrix before implementation

Existing staff origin -> session and CSRF -> Sales station -> guided Brief.
Add a lazy sibling -> POST sales/ask -> closed bilingual plan -> same
authority -> commercial SQLite projections -> verify -> scoped rows ->
translated table, summary and meter. Reopen by running the read again.
Customer portal and security Chat have no route to this session.
Correction -> official journal or review -> fresh read and digest.
There is no training here. Provider regression -> remove optional planner
binding -> deterministic questions and original reports. Classifier
review and rollback remain independent in stage 07.

| Need | Authority and extension | Check | Withdrawal |
| --- | --- | --- | --- |
| Comparison and advice | Brief and posted journal, branch report role | Independent receipts, refunds, missing days, rounding | Guided reports |
| Entries | Authorized flow buckets only | Aligned hour and gap | Insights |
| Repeat and expiry | Eligible cohort and lots | Suppression | Loyalty |
| Queue and credit | Active shift and history | Claim, return, grant loss | Orders |
| Campaign and own earnings | Review and Team view | Budget, correction and isolation | Original sections |
| Resume and evidence | Session-bound browser selections, fresh authorization | Browser and API replay | Clear tab |
| Resource limits | Existing SQLite and optional staff selector | Synthetic ASGI p95 <250 ms, p99 <1 s, lazy JS <15 kB gzip | Remove binding |

No new dependency, database, worker, financial command or media permission.

## Using the panel

* Owner. Rehearse with fictional accounts only. Enable Sales in the
  existing staff configuration. Customers, Insights, Team, Orders and
  attribution keep their existing switches. A frozen organization cannot
  use the assistant. No model, account linking or additional enrollment
  is required. Use [sales](sales.md), [orders](implementation-sequence.md),
  [campaigns](campaigns.md) and [incentives](team-incentives.md) for changes,
  disputes, economic limits and approvals. No command is exposed here.
* Installer. Use schema 013 and both production bundles together. Keep
  the existing HTTPS origin, private storage, offline wheels and local_ai.py
  packaged with the service. Use the regular create_app(settings) for
  deterministic mode. No new packages, licenses, migrations or listeners.
  The staff UI downloads its assistant chunk only on demand. No portal,
  Frigate route, configuration generator or socket topic changed.
* Operator. In Sales and loyalty select the branch and register. Open
  Staff assistant. Sellers open the same panel above Orders. Try Sales,
  And yesterday?, Why?, then What would you try? Choose Reporting days
  from 1 to 31, a last local date and currency. Relative days override
  those dates. The Tuesday question uses the Tuesday strictly before
  yesterday, including when yesterday itself was Tuesday. Why and trial
  retain this comparison until you change dates. Reports opens the
  current period in the existing guided view. Check source performs a
  fresh authorized read. Later entries can legitimately change the rows.
  Use the receipt field for a split, or choose a plan or campaign ID.
  No command can be triggered by typing, selecting evidence or retrying.
* Administrator. A denied read calls for checking sign-in, current branch,
  role, feature restrictions, freeze and active drawer before retrying.
  A partial period calls for checking missing postings, late imports and
  the independent close. For unavailable reads check space, contention,
  audit and source health. Never infer misconduct from an aggregate.
  Keep the existing support and retention procedures. Do not paste
  credentials or personal information into titles or questions.

### Access and interpretation

| Question | Effective authority | Evidence and limits |
| --- | --- | --- |
| Sales, why, trial | Owner, admin, assigned manager | Branch Brief in one currency. Reports are branch-wide even when selected from a register. Reopen the daily rows or the original report |
| Repeat, expiry | Same roles plus Customers | Eligible active members with segmentation and no portal request. Withhold counts below five, including the intersection. Expiry covers positive remaining points on branch-issued lots due in the next 168 hours. Excludes other prize types and individual balances |
| Entries | Report roles with Insights and midnight business boundary | One completed local day, branch currency. No media, tracking IDs, identities or motion. No line length or checkout timing without arrival and service timestamps |
| Waiting orders | Open shift of the operator with effective Orders grant | Up to 50 active records from the branch queue including own leases. No tokens, notes, items or customer data |
| Split | Attribution and history permission, actual register policy, matching selected register | Current participant or posting operator sees own share if present. Manager and owner see anonymized amounts. Approval and dispute stay in Orders |
| Commission and goal | Team, assigned cashier or seller, listed plan and personal view | Only the signed-in member, at most 50 evidence lines. Incomplete fees suppress the estimate. Compare with latest complete close or adjustment when available. A target is the first individual net threshold |
| Campaign | Owner or assigned manager with Customers | Latest 50 choices. Reuse pinned terms, official tie and stock allocation, verify closed snapshots. Review holds and restrictions before interpreting projected availability |

POST /api/v1/sales/ask accepts only Question in commercial/staff_chat.py.
The same-origin staff cookie and CSRF proof are required even for an
empty question, which returns permitted suggestions. The conversation
ID carries no authority. Client filters are untrusted. The server matches
whole normalized phrases, rejects extra fields and chooses all actions.
Unknown, negative, mixed or unsupported requests yield clarification.
Wait and motion have dedicated explanations. No HTML or generated links
are accepted. Names and notes never become instructions. The result
contains effective scope, zone, currency, cutoff, rows, status, warnings,
source and revision. An opaque subject is checked again before returning
a reference. The revision identifies the projection, not the whole store.
The audit retains the tool category and digest under the normal audit
policy. Existing Team view audit applies as well. No raw prompts, answers,
provider text or training examples are stored in commercial tables.

A thread keeps only an optional title, ID, current filters, expiry and up
to six tool names. Eight threads per tab and session scope, 15 minutes
from the last successful selection. Restore replays the selected tool
with current filters and asks again for sensitive references. Expired
items are pruned during use and on reopening. Delete removes the selected
entry. Logout clears the tab namespace. When storage is unavailable the
session can still use the form. Drafts remain in memory across cancellation
and recoverable errors. No background conversational job survives restart.

### Arithmetic and source quality

Net is posted gross less posted returns. A partial return posted later
also restates remaining sales on the original day. Average is remaining
divided by valid tickets, rounded half up in minor units. Never divide
by zero. Missing postings do not establish zero activity. Withhold
comparisons for open or discrepant closes, failed reconciliation, partial
days or absent coverage. Provisional results describe the recorded state.
Only compare like currencies. Let R be remaining sales, N valid tickets
and D posted net change. Round the volume effect (N1 - N0) * R0 / N0
once, halves away from zero. Basket is R1 - R0 less volume. Timing is
D less the change in R. Their exact sum is D, including late refunds.
The trial is a hypothesis with a cost and a comparison metric. No
attribution of causality, margins or product mix is made.

Hourly rows require one non-calibration access revision and contiguous
five-minute buckets without gaps, ambiguous, late or incomplete events.
Gross and ticket totals must match the day. Compare each local hour
with the daily hourly means using integer cross multiplication. Put
above-average entries with below-average gross first. Entry crossings,
completed visits and posted tickets are different observations. Never
turn tickets per visit into a percentage of buyers.

### Resources, extension and recovery

The read endpoint admits two concurrent requests per process. Further
requests receive 503. The eight-second deadline includes an optional
four-second planner allowance. Disconnect cancels selection and signals
SQLite through a request-local progress handler every 5000 instructions.
The handler in Service.store also covers nested authorized Team calls.
Blocking work runs off the API event loop. SQLite lock waits and Python
cleanup can outlast the deadline. No unbounded retry or shared answer
cache. Brief retains its 50000 source limit, campaign projection checks
50000 entries, Team retains its receipt cap. At most 50 result rows or
62 daily evidence rows. A separate read-only campaign projection is
necessary because ordinary review appends a campaign event. Both use
the same pinned rules and allocation verifier.

For an isolated provider rehearsal inject a staff-only Planner through
create_app(staff_planner=..., settings=...). Follow [local AI](local-ai.md)
for the two locks, health, authority and redacted audit callbacks.
Only a recognized sales phrase can reach the selector. Probe selection
and abstention before proposing a read. No raw results go to the model.
Invalid, absent or slow providers leave the guided calculation available.
A denied grant stops delivery. To add a provider implement Selector and
repeat both contract suites. To add a question extend Tool, PHRASES,
access, projection, labels, formulas and the bank together. Sensors and
classification remain separate. Use [sensor profiles](../../sensors/profiles.md)
for new inputs and the stage 07 review process for future classifiers.

Take a normal consistent commercial backup. Restore to a fresh path,
keep the sales freeze and reconcile all later external receipts and
decisions before independent resume. No conversation is restored and
no command is replayed. Roll back the matched bundles and server to
the parent after backup, preserving schema 013 and all subsequent
economic history. Clear tab data. No separate database or weights to
remove. Rehearse withdrawal by leaving the planner unbound, opening
Checkout and Reports, and verifying the independent portal origin.

## Reproduction and evidence

Use Python 3.11.18 with commercial/requirements-test.txt, Ruff 0.17.8,
mypy 2.5.0, Node 24.16 and locked packages. The local Windows setup
used an isolated interpreter and uv for environment creation because
the default Python was 3.14 without Ruff. No changes to runtime or
lockfiles. In commercial/web run the following with that Python on PATH.

    npm ci --offline --no-audit --no-fund
    npm run lint
    npm run i18n:check
    npm run build
    npm run e2e -- --workers=3 --timeout=90000 --grep "staff questions|orders:|campaigns:|incentives:|sales:|independent customer"

At repository root run

    ruff check commercial
    ruff format --check commercial
    python -m mypy --strict --follow-imports=silent commercial
    python -m unittest discover -s commercial/tests
    python -m unittest commercial.tests.test_staff_chat
    python -m commercial.tests.staff_load
    python -m commercial.tests.ai_load both
    python -m commercial.deployment.rehearse

### Joint bank for stages 07 and 08

Keep these as executable cases so translations, permissions and
expectations travel together. Never pool prompts, histories or credentials.

| Domain | Fixed source | Local replay |
| --- | --- | --- |
| Commercial | [BANK and staff projections](../../commercial/tests/test_staff_chat.py) | 40/40 bilingual routes, 16 sales or explanation turns checked against guided report fields. Twelve unsupported requests, six timing or video abstentions and six insufficient coverage or privacy cases returned no rows. No unexpected figures. Additional orders, compensation and campaign cases exercise positive paths |
| Security | [SecurityChat.test_reference](../../frigate/test/test_security_chat.py) | 40 cases included in this run of the unchanged security suite. Retain separate fixtures and admin session |

Test receipts include 25000 plus 10001, one duplicate refusal, average
17501 and a 10000 refund leaving 25001 and average 12501. A separate
late posting preserves original net 25000 but restates the average to
15000. The next day shows volume 0, basket 5000 and timing -10000.
USD Tuesday data uses an independent synthetic daily fixture. The
hourly fixture reconciles 290 entries with one 100-unit receipt,
marks an hour with 14 entries and zero sales, then rejects late data.
The eligibility fixture releases 10 points and five repeat buyers and
suppresses both after withdrawal. A 60 percent allocation yields 1200
then 900 on return. Dispute withholds an incomplete estimate. Correction
removes the former participant's evidence and grants 2000 to the new
recipient. A budget of 100 falls to 90 against official review. These
figures are minor units except counts, points and percentages.

Staff bank inclusive p50/p95/p99 in ms were 22.71/31.20/37.68 on the
focused run, 21.91/98.46/235.12 during concurrent discovery and browser
work. The following runs used 100 calls per operation and size, two
concurrent synthetic readers and the active checkout endpoint. Times
include in-process ASGI transport. No device or network latency.

| Synthetic profiles | Sales question ms | Checkout overview ms |
| --- | --- | --- |
| 100 | 25.73 / 36.61 / 53.59 | 14.33 / 20.73 / 24.24 |
| 1000 | 29.28 / 36.19 / 37.80 | 13.76 / 20.26 / 24.19 |
| 10000 | 72.63 / 92.05 / 141.00 | 14.48 / 20.48 / 35.51 |

Both budgets passed. The simulated shared planner ran 45 seconds,
341 staff and 342 security calls with a peak of one active selection.
Staff p50/p95/p99 were 94/125/125 ms and security 94/125/134 ms.
Combined process CPU time was 0.78 seconds. This tests serialization
with a delayed double only. It gives no real first-token, GPU, thermal
or video capacity estimate. About 9 GiB of free disk at setup. No
weights, physical scanner, live data, real inference, deployment,
screen reader or field approval. Combined media, training, saturation
and recovery measurements remain with stages 08 and 09.

### Regression log

* Discovery passed 162 tests in 144.909 seconds. After adding the two
  final cancellation and correction cases the focused suite passed
  all 14 in 24.198 seconds. Ruff checks and strict mypy passed on 81
  files. An early campaign test caught the ordinary review event on
  the read-only connection. Extracted the shared allocation verifier
  and reran. Replaced an invalid spaced receipt reference with a valid
  hostile-looking token. Corrected typing for planner imports, failure
  codes, test headers and projection dictionaries.
* Production builds, lint and translation checks passed. The lazy chunk
  was 8.80 kB or 3.35 kB gzip. Sales was 27.39 kB or 8.11 kB gzip.
  Production Playwright uses a private ASGI bridge without network
  ports. The owner checked 100.51, opened daily evidence and Reports,
  renamed, recovered and deleted a thread and asked about queues.
  Cashier checked the queue without a handoff token. The extra Spanish
  seller test timed out waiting for a plan. Set the Python pipe to
  UTF-8 and fixed an intermediate assertion that matched the menu
  request. Require the actual goal reply before choosing a plan.
* Repeated [the stage 05 directed Linux command](security-chat.md#reproduction-and-evidence)
  on the unchanged NVR tree with version 0.19.0-c8d83797c, an archived
  source tree, isolated temporary filesystems, networking and health
  checks disabled, existing local image and preloaded Keras applications.
  All 198 passed in 12.914 seconds. No image build. The unchanged
  node web/e2e/scripts/lint-specs.mjs reproduced 20 errors in 49 files
  on the parent. No NVR source or spec difference. No full NVR suite.
* The final three-worker browser run passed all 30 in 1.1 minutes,
  including the three previously timed-out Spanish seller cases, desktop,
  tablet and 375 px Chromium, light, dark, high contrast, keyboard,
  English and Spanish. These checks cover accessible roles and labels,
  numerical formatting, table output and overflow. No formal accessibility
  certification or manual screen reader session.
* Package the committed source 4b3d9ef39e5bd3044bce48b73f38599949ec09eb
  with python -m commercial.deployment.package . stage06.zip and run
  python -m zipfile -t stage06.zip. Extract into a fresh empty directory,
  copy commercial/deployment/rehearse.py there and run python -m rehearse
  from that directory. Archive validation and standalone rehearsal passed.
  The staff endpoint returned a missing average for empty sales, the portal
  denied the route and the restored database refused the old session.
  Snapshot 1028096 bytes, backup and restore each about 47 ms. The unsigned
  archive, isolated environments, build outputs and temporary results were
  removed after validation. No service was installed.
