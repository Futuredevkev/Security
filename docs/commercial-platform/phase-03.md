# Phase 3 validation record

Local synthetic validation on Windows, December 19, 2026. Branch `codex/phase-03-customers` starts at `31bc0541e442e226c703e2e6935476017349dd51`. The owner authorized implementation only. See [staff guide, API and rollback](customers.md) and [handoff](handoff.md).

## Design and change inventory

- 4125d40e1 introduced commercial schema 003 and restore behavior in db.py with the migration expectation in test_db.py. da12e1e1f finalized subject-local event sequences and the active directory index in the same unreleased migration. Upgrade from released schema 1 or 2 directly to the final tip. Discard intermediate synthetic fixtures.
- da12e1e1f added customer_inputs.py, customers.py and tests/test_customers.py. Changes to api.py, models.py and service.py reuse validated private configuration, authentication, CSRF, keyed command fingerprints and the existing transaction store. No changes to Frigate API, event streams, security alerts or generated files.
- 7d63b7615 added web/src/Customers.tsx, QR notices under web/public, and the pinned qrcode.react 4.2.0 dependency in package.json and package-lock.json. The local SVG encoder avoids a third-party QR service. ISC and bundled MIT notices are in [qr-license.txt](../../commercial/web/public/qr-license.txt). No Python dependencies added. main.tsx, Resources.tsx, Monitoring.tsx, api.ts and both locale files reuse the shell, time formatter, scoped picker, cancellation, retry and session logic. The production bundle is exercised by e2e/admin.spec.ts and e2e/bridge.py.
- 5a1140101 limits directory results and keeps customer IDs out of the immutable branch log. ccc6ef9fb adds customer_benchmark.py. Use `git diff --name-status 31bc0541e..HEAD` for the complete manifest.

The existing single writer keeps authorization, receipt, state and audit atomic. A dedicated database per customer or a new queue would complicate scope enforcement and recovery. All successful reads also take the writer lock for access audit. Reconsider the storage design if sustained contention exceeds the one-second lock budget, search misses its 150 ms p95 goal, or multiple sites require one shared authority. Monitor 503s, route latency, disk, WAL and audit growth. Search uses indexed alias and ID ranges, including a partial index for active records. Credential lookup uses a unique digest index. Subject-local version slots provide stable history ordering without exposing global traffic. Counts and last visit update incrementally. No profile cache, automatic identity matching, biometric gallery or link to anonymous Insights.

## Reproduction

Use the [phase 2 commands](phase-02.md#reproduction) with Python 3.11 and Node 24. Run from the full checkout, since the bundle imports shared UI primitives and themes. Point COMMERCIAL_PYTHON at the test interpreter. Additionally run the following from the root.

```powershell
python -m unittest commercial.tests.test_customers
python -u -m commercial.customer_benchmark
git diff --check 31bc0541e..HEAD
```

Use the separate NVR test environment for `python -B -m unittest discover -s frigate/test -p test_security_alerts.py`. No server or external input is needed. The benchmark needs 3 GiB of free temporary space. It creates and cleans up a temporary fixture.

## Acceptance and review

| Criterion | Evidence on this host |
| --- | --- |
| Optional operation and compatibility | test_default_off_and_validation checks old settings, disabled routes, CSRF, strict consent, unknown fields and invalid aliases. test_phase_two_upgrade_and_restore and the storage suite exercise old and fresh schemas, interrupted migration and snapshot handling. |
| Voluntary enrollment, rights and identification | test_rights_and_minimal_storage covers correction, credential replacement, case-insensitive presentation, revocation, closure, subject export, erasure and inspection of logical SQL dumps. Retry cannot redisplay a credential. |
| Consent and visit accuracy | test_explicit_visits_and_withdrawal covers independent opt-in, explicit confirmation, 299 and 300 second boundaries, replay after withdrawal, last visit and total. No claim of verified personal identity. |
| Access and privacy | test_scope_and_roles covers branch, organization, cashier register, manager, admin, owner, disabled account, inaccessible closed records and foreign scope. |
| Concurrency and failure | test_concurrent_receipts_and_rollback injects a failed receipt, races four enrollments with one key and four confirmations with separate keys. One code and one visit succeed. |
| Search and history | test_search_ties_and_history_pagination covers accented aliases, 26 equal names and 101 timeline events without overlap. |
| Browser | Two customer workflows on each of desktop, tablet and mobile cover required permission, print media, manual scanner-style submission, export, withdrawal, revocation, erasure, language switching, cashier restrictions and viewport width. Desktop and mobile profile captures inspected. No optical reader, printer, assistive technology or human interaction certification. |
| Independent review | A separate QA agent wrote and ran the seven integration tests. A reviewer identified staff references in export, inactive records visible to other roles and stale UI after a flag change. Export now excludes actor and register, closed records require owner access, and session verification checks the flag. A second pass confirmed fixes and reran all seven tests. |
| Scope | Sales, loyalty, customer portal, remote synchronization, biometrics and later phases excluded. Field and Linux evidence still pending. |

The phase 2 baseline passed 51 commercial tests and 33 alert tests. An initial concurrent workspace run lost the ASGI bridge in five mobile tests. Reproduction in an isolated archive with the shared UI and themes passed all 18 tests. Its Insights benchmark measured p95 of 28.181 ms for writes and 83.323 ms for history. This does not close F2-48 or F2-49.

Final phase 3 run used Python 3.11.18, SQLite 3.55.0, Node 24.16.0 and npm 11.13.0. All 58 commercial tests, 33 isolated alert tests and 24 Chromium scenarios passed. Expected injected storage errors were sanitized. The NVR fixture emitted a preexisting TestClient deprecation warning. The Python environment lacked pip, so uv pip check verified 32 packages. Ruff lint and format, strict mypy on 35 files, npm ci, ESLint, Prettier, locale parity, TypeScript and Vite passed. Main JavaScript grew from 402.78 to 411.29 kB (128.39 to 131.55 kB gzip). Customers loads separately at 26.23 kB (9.33 kB gzip).

## Local measurements

Each stage adds synthetic profiles with ten events each by SQL, excluding fixture creation from timing. The dataset grows across stages and includes previous test writes. Each row uses 100 HTTP searches for a late matching prefix with one worker and 100 distinct confirmations with four workers and four staff sessions, using the same owner account. Times include the in-process TestClient, application checks and commits. Percentiles are inclusive in milliseconds. Peak Python allocations come from 20 additional searches. Main file bytes exclude sidecars.

| Profiles | Search p50 / p95 / p99 | Visit p50 / p95 / p99 | Search / visit requests per second | Main bytes | Peak traced bytes |
| ---: | --- | --- | --- | ---: | ---: |
| 1,000 | 10.39 / 15.13 / 19.89 | 23.39 / 81.40 / 89.80 | 90.9 / 122.9 | 3,825,664 | 169,494 |
| 10,000 | 8.70 / 11.21 / 11.67 | 19.33 / 83.85 / 116.15 | 109.2 / 124.5 | 36,024,320 | 170,002 |
| 100,000 | 8.83 / 10.40 / 10.60 | 17.31 / 77.00 / 93.12 | 110.9 / 131.9 | 357,425,152 | 167,558 |

Before minimizing the directory projection, 100,000 profiles yielded p95 of 10.70 ms search and 73.85 ms visit. The rerun remains under the search target. Do not infer causation or sustained capacity from these short samples. Native memory, network, TLS, hardware contention, crash recovery objectives, privacy procedures and NVR coexistence require separate representative validation. Review for local integration only after explicit approval. No production recommendation.
