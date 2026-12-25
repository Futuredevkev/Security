# Main PC handoff for Antigravity

December 22, 2026. Work in progress. The owner explicitly requested a transfer
to Antigravity on the main PC and one push of all repository work to
codex/product-quality. The laptop writer stops here. This is not a release.
Do not start another Codex chat, run automations, deploy or push again.
The latest product commit at transfer is eee1eb810. The handoff commit
follows it. Use the remote branch tip, not a hard reset to any earlier hash.

## Reconstruct before editing

1. Verify the Futuredevkev/Security remote, all worktrees, current branch,
   status and local-only commits. Fetch origin. Preserve local work.
   Fast-forward only on codex/product-quality when clean and compatible.
   Otherwise use an isolated worktree from the fetched tip and compare both
   histories before reconciling. Keep one writer. Leave stable branches alone.
2. Read AGENTS.md and CONTRIBUTING.md at repository root. Read the complete
   [owner transfer instructions](sources/OWNER-LAPTOP.txt) as historical
   source material. The current destination is the main PC. Replace laptop
   paths with local equivalents. The old sync target c944ddbaf is the start
   of the laptop work, not a destination.
3. Read [the original audit prompt](sources/PROMPT-AUDITORIA-INTEGRAL.md),
   [phases](sources/AUDITORIA-FASES-01-09.md), [guide](sources/guia.md),
   [handoff README](README.md), [checkpoint through the end](CHECKPOINT.md),
   [original scope](../continuation-pack/mandato-original.txt) and all nine
   continuation documents. Follow referenced documents. Consult inventory.csv,
   modules.csv, normalized.csv, projection.csv and the working matrix.csv.
   Preserve source text and row IDs. Use Git history and actual tests to
   check every claim. Old checkpoints describe earlier attempts.
4. Talk to the owner in Uruguayan Spanish. Use US English for new technical
   content. Continue the full audit, implementation, design, testing and
   evidence autonomously. Respect all isolation and approval boundaries.
   Use synthetic inputs, no real cameras, private data, models, credentials,
   production services or real payments. No surveillance-based attribution.
   The owner has already received the upstream discussion advisory.

## Current position

The 1,050 matrix entries are source statements, not equal units of work.
852 unassessed, 132 partial, 60 complete, four out of scope, two externally
blocked. Revalidate historical results. No credible completion percentage.
The original Frigate reference is aa063a28d, stable is b0c13d07b, received
is afcf97583, pre-transfer implementation is 2fa566136 and previous desktop
handoff is c944ddbaf. Compare each reference for its intended purpose.

Work on the laptop included Live and Review persistence, strict browser
fixtures, responsive controls and access changes, optional dependencies,
sensor evidence, local assistants, A02 and A05 coverage and forecasting,
commercial permissions, order attribution and recovery, ranking privacy
and performance measurement. See the chronological commit list below,
the checkpoint, visual directory and [register results](register-comparison.md).
Local paths beginning with ../ in lab notes may refer to the laptop lab.
Its virtual environments, raw traces, test outputs and disposable databases
are not part of Git. Recreate them locally. Do not copy machine secrets.

## Resume in this order

1. Rebuild isolated dependencies and reproduce the latest tests. Do not
   run performance tests concurrently with other heavy suites. The strict
   NVR run nvr-full6.log was still running at case 825 of 1,008 at the
   transfer snapshot. No final result. The previous run had 855 passed,
   152 skipped and one unexpected failure in history navigation. d670c7dae
   changed the seed setup. Focused runs passed. Recreate the isolated
   Linux review bridge per CHECKPOINT.md and set FRIGATE_REVIEW_TEST_PYTHON
   and FRIGATE_REVIEW_TEST_WSL as appropriate. In web run npm run e2e:build
   then with E2E_STRICT_ERRORS=1 run npx playwright test --config
   e2e/playwright.config.ts --workers 2 --reporter=list. Inspect every
   unexpected failure and skipped profile. Collector meta failures are
   intentional only where explicitly marked.
2. Rebuild commercial/web with npm run i18n:check, npm run build and npm run
   lint. Set COMMERCIAL_PYTHON to the isolated interpreter. Run npx playwright
   test --workers 1 --reporter=list. Earlier 69 passed before later additions.
   Recheck mobile draft loss, expiry, logout, credit review, reload and focus
   at 320 px. Repeat the orders test with ORDER_QR_PYTHON pointing to a Python
   interpreter with cv2 and numpy. Set ORDER_QR_WSL only for a WSL interpreter.
   No camera is required. Check both manual and decoded handoff. Keep the
   default timeout, reproduce cold-start issues and retain failed attempts.
3. From root run python -u -m unittest discover -v -s commercial/tests,
   python -m mypy --strict --follow-imports=silent commercial,
   python -m ruff check commercial and python -m ruff format --check commercial.
   The prior 192 passed before recent changes. Verify the new cases together.
   Recreate the isolated Linux environment, run python -u -m frigate.test -j 1,
   the 30 documented integration modules and mypy per checkpoint. Prior Linux
   results were 2,763 tests, 463 overlapping integration tests and 516 files
   checked. Repeat sensor, learning, recovery and packaging suites per scope.
4. Keep release blocked. A mixed campaign review returned HTTP 503 on one
   run. Later runs missed latency budgets. At 10,000 profiles mixed purchase
   p95 was 295.21 ms and ranking 678.87 ms. Paired ranking was 425.60 ms.
   Measure stable idle, contention and recovery. Preserve writer deadlines,
   WAL durability, permission revalidation, error evidence and budgets.
5. Continue the entire matrix, including all roles, design and accessibility
   comparisons, recovery and rollback, integration and missing functionality.
   The recent order review is only one part. Check corrected credits against
   the original order card, disabled rules, duplicate prevention and POS
   provenance. Keep the original safety, recording and privacy priorities.
   Record evidence and update the checkpoint in small commits. Finish all
   locally verifiable work and the 17 deliverables in owner section 9.
   Give separate laboratory, pilot and production decisions. Document exact
   remaining external tests, prerequisites, acceptance and reversals.

## Laptop commits in chronological order

- 2936b9872 Record laptop intake and verify historical references in the working matrix
- 63ca3232d Persist synthetic review writes and derive calendar and rolling counts per test
- 5c5d4d983 Trace synthetic review checks and preserve outstanding API and browser work
- 389d4d503 Reconcile historical inventory and laptop browser and commerce runs
- b20ec03fa Model absent recording coverage, motion and GenAI roles in browser fixtures
- 789301af3 Consume review confirmations and supply touch coordinates in strict browser tests
- 8891ad505 Drop acknowledged review IDs from overlapping selections after a late response
- c4c9cb1b5 Check the rolling alert count before and after reload
- 05644d0e2 Trace late response failures, retries and laptop selection evidence
- 1d37f7e3a Model unavailable JSMpeg streams locally and remove the WebSocket error exemption
- 4520cf4d5 Avoid redundant still requests when Live mounts and visibility settles
- 8997c746e Accept ID-only review writes and reject empty identifiers in browser fixtures
- ea7726ee9 Record Live request traces, isolated Linux setup and commercial browser evidence
- 92b953353 Verify per-user review readback and counts after duplicate and mixed batches
- efbd14e71 Confirm per-user review batches after an authorized SQLite upsert
- b8d613f38 Trace Review database checks and preserve isolated Linux attempts
- 885de6294 Require stored review confirmation across Live, Review and history cards
- 5c453497a Reconcile historical branch requirements and record browser confirmation evidence
- 00c528d73 Separate admin configuration validation from saving and omit parser tracebacks
- 4194e645c Remove probe credentials and query strings from collected browser errors
- c8189e8bc Link synthetic reviews to events and scope expected failures to individual flows
- 50767daa9 Scope the injected null detector failure to the status bar recovery test
- e112418c8 Trace Linux retries, recovery validation and interrupted browser coverage
- d22cfe56e Validate recovery drafts without saving and require confirmation before restart
- 36219353b Map local evidence reads and the review lab rollback boundary
- a6d6e6c51 Record editor recovery evidence and track assistant architecture checks
- d83946f4d Wait for decoded fresh grid frames before migration reloads and layout editing
- df2758855 Open local evidence without a model and reject stale session checks
- f5a61e344 Distinguish inconsistent sales totals from incomplete hourly coverage
- 65ddb2372 Verify that expired administrator sessions cannot reopen local evidence
- 2ba5e2945 Record offline regression runs and distinguish assistant evidence limits
- fefca0d2a Wait for a measured Live grid before mounting camera images
- bdb28c335 Mock storage usage and scope the expected model rate limit to its route
- e6f2b8de5 Make recording history actions accessible and keep failed changes retryable
- a5c63d16c Keep later selections and require success for review deletion
- 0ea43c817 Describe idempotent deletion without claiming physical media removal
- 8ae001bc1 Track history and grid evidence and distinguish received guide checks
- 2fe55eb1f Compare inherited settings checks by file and trace assistant boundaries
- 198199e4c Exclude dwell-only intervals from sampled access rates and matched comparisons
- d04124f2c Require crossing evidence for traffic comparisons and demand forecasts
- 77a842602 Trace A05 mixed coverage regressions through commercial reports
- 69a1e7978 Give sampled entry rates a stable scale and labeled narrow-screen values
- b2e42b94b Reject overlapping offline zones and apply exclusions before projection
- 14463719f Record narrow-screen comparisons and limits of zone and queue evidence
- d670c7dae Seed recording preferences without abandoning an active Review page
- 45dff2f3d Load optional planning code only for enabled staff questions
- cf1de8c1c Track checkout dependencies, recovery evidence and review navigation retries
- e85ed73fb Verify order discount caps and stale terms across all four scopes
- 0cd2329fa Preserve paired and mixed latency results, failed campaign review and power-state limits
- baad2f556 Revalidate ranking permissions in one indexed query per page
- e871153a2 Record ranking privacy and latency checks after batching
- 37dce89a1 Verify exact splits and independent correction of pending seller credit
- 7ea0e6498 Exercise four separate staff roles and dated POS mappings at checkout
- 275a923a8 Trace seller credit, disputes and import boundaries to local evidence
- d94dd33ae Exercise checkout with the decoded seller QR in the isolated browser test
- eee1eb810 Protect unsaved seller order lines from refresh and credit actions
