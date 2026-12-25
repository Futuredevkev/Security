# Phase 4 sales and loyalty validation

Local synthetic work on Windows on December 19, 2026. Branch `codex/phase-04-sales-loyalty` descends from the phase 3 integration record `0e0ebb06d`. This record covers software behavior on a laptop. Release, integration, physical operation, compliance and capacity remain separate decisions.

## Scope and reproduction

Use the [phase 2 reproduction steps](phase-02.md#reproduction) with the commercial test lock, omitting the Insights benchmark. Build both web applications before Playwright. Use the [checkout procedures](sales.md), [accounting rules](loyalty.md) and [portal contract](portal.md). The commercial database advances through 004 loyalty, 005 portal, 006 sales and 007 closed-link index. No changes to NVR sources, contracts or dependency locks. Disable the optional portal first, then sales. Preserve the upgraded file, restore only a matching protected snapshot to a new path and reconcile later transactions and rights requests independently before resuming.

Run the following additional checks from the root in the isolated commercial environment.

```powershell
python -m unittest commercial.tests.test_sales commercial.tests.test_portal commercial.tests.test_loyalty
python -u -m commercial.sales_benchmark --profiles 10000
git diff --check 0e0ebb06d..HEAD
```

## Acceptance evidence

At code tip `6a55f526f`, all 92 commercial tests passed in 100.293 seconds.
Injected storage, batch and verification failures produced expected error logs.
The isolated alert suite passed 33 tests. Dependency checks, Ruff lint and
format, strict mypy on 50 files, npm ci, ESLint, Prettier, locale parity,
TypeScript and both Vite production builds passed. Main JavaScript was
427.88 kB for staff and 346.93 kB for the portal, with Sales loaded separately
at 23.25 kB. No full Linux NVR suite ran on this laptop.

| Criterion | Evidence and limits |
| --- | --- |
| Checkout and correction | Split tender, exact totals, receipt collision, duplicate warning, cash movements, close variance, referenced returns, separation of duties and original channel allocation in test_sales. Payment processing, fiscal documents and fulfillment remain external. |
| Economic uniqueness | One ID after 100 attempts on eight threads. A different payload with the same key fails. A child process exits after the journal and before audit, then a second exits after commit without returning a receipt. Retrying the same key leaves one sale, two points, expected cash of 65000 minor units and zero reconciliation mismatches. A separate writer forces a 503 and the subsequent retry posts once. No power-loss or physical storage claim. |
| Loyalty | test_loyalty covers rounding, versioning, capped promotions, tiers, grace, referrals, stock races, coupons, expiry, shared holds, debt and linked refunds after erasure. A surviving link cannot be used to inherit the closed branch's history. |
| Scope and privacy | Cross-organization status, replay, history, ranking, report and export requests are denied. Cashier and branch denials, rights export, consent withdrawal, partial coverage and erasure are exercised. Keep rankings private. Financial rows can remain identifiable by context. Retention and notices require site review. |
| Portal | Separate application, voluntary registration, credential rotation, session expiry, permissions, authorization races, QR presentation, coupon use, closure and restore tested with synthetic clients. Separate proof is required for spending. No camera identity or face data. |
| Recovery | Failed audit rolls back the sale. Corrupt verification work freezes the organization. Restore revokes access and requires reconciliation. Additional temporary databases migrated from 003 and 006 to 007 with organization retained, integrity OK and no foreign key violations. Query plans use loyalty_closed_links for closure checks and loyalty_first_expiry for overdue lots. |
| Interface | 42 Chromium scenarios passed across desktop, tablet and emulated mobile with intercepted production builds and an in-process ASGI bridge. Includes English and Spanish, keyboard, split tender, program editing, registration, interrupted body, lost acknowledgment across reload, returns and portal. Browser run spanned the addition of the 007 index. No physical scanner, printer, accessibility certification or gateway validation. |

An independent agent reviewed the checkpoint, then inspected both fixes. A successful response with an interrupted body now preserves the original key for status recovery. A closed shared membership cannot be attached to a replacement identity at that branch. The second pass found no further synthetic blockers. Deep per-member lot histories remain a scaling risk because expiry and allocation run inside the writer.

## Measurement conditions

Windows, Intel Core i7-6500U, Python 3.11.9, SQLite 3.45.1. Synthetic temporary WAL database, local ASGI clients, no network transport, TLS, broker, video, accelerator or NVR workload. Each stage adds ten one-point lots per new profile and carries earlier test activity forward. Three warmups per operation, then 20 serial samples for account, report and ranking or 100 samples for purchase, redemption and refund approval. Percentiles use inclusive interpolation. Latencies cover the final call. Throughput includes preparation such as a preview, proof or return request. Reads and writes use real staff authentication. Fixture inserts do not represent reconciled fiscal records.

The first run overlapped frontend work. At 1,000 profiles the p95 values were 107.10 ms for account and 113.30 ms for purchase. At 10,000 they were 109.53 and 323.80 ms. The run stopped on HTTP 503 during redemption preparation. A second attempt without browser load also encountered 503 during redemption at 100 profiles. The initial harness stopped at the first rejection. The revised benchmark reports up to two retries per request after 100 and 200 ms, reusing the original key and payload. It fails on an unresolved response. This changes only the test harness. Normal test cases still check the first response.

### Completed laptop run at 6a55f526f

One run without concurrent browser or unit suites, 101.52 seconds including fixture work. Database and sidecar bytes at stage start were 1,929,216, 14,200,832 and 129,775,864 respectively. The maximum observed process peak working set was 96,944,128 bytes from Windows process sampling approximately every 750 ms. A temporary timing wrapper around Database.transaction measured elapsed time from entry to successful writer admission, including connection setup and version check. Across 2,791 admissions including fixtures and verification, p50/p95/p99 were 14.41/48.89/290.14 ms, maximum 1367.08 ms. This is broader than lock wait alone. No retry was exhausted.

| Profiles | Registers | Action | p50 ms | p95 ms | p99 ms | Flows/s | 503 retries including preparation and warmup |
| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 100 | 2 | account | 22.44 | 24.15 | 24.66 | 45.83 | 0 |
| 100 | 2 | purchase | 51.14 | 109.57 | 500.13 | 15.72 | 0 |
| 100 | 2 | redeem | 51.03 | 74.48 | 292.38 | 10.54 | 0 |
| 100 | 2 | approve | 45.36 | 68.38 | 225.85 | 10.31 | 0 |
| 100 | 2 | report | 34.89 | 55.12 | 59.16 | 25.83 | 0 |
| 100 | 2 | ranking | 39.17 | 46.08 | 48.4 | 25.38 | 0 |
| 1000 | 2 | account | 29.1 | 393.67 | 427.49 | 14.78 | 0 |
| 1000 | 2 | purchase | 49.27 | 83.52 | 1785.56 | 15.66 | 1 |
| 1000 | 2 | redeem | 50.3 | 73.31 | 84.88 | 12.4 | 0 |
| 1000 | 2 | approve | 41.62 | 71.29 | 447.16 | 10.91 | 0 |
| 1000 | 2 | report | 38.57 | 46.42 | 62.37 | 24.49 | 0 |
| 1000 | 2 | ranking | 60.63 | 157.19 | 966.71 | 8.5 | 0 |
| 10000 | 4 | account | 28.9 | 32.31 | 33.2 | 34.65 | 0 |
| 10000 | 4 | purchase | 74.63 | 119.53 | 439.98 | 20.24 | 1 |
| 10000 | 4 | redeem | 69.92 | 97.66 | 323.81 | 18.45 | 0 |
| 10000 | 4 | approve | 63.49 | 114.12 | 766.8 | 18.05 | 0 |
| 10000 | 4 | report | 81.31 | 125.49 | 634.44 | 8.65 | 0 |
| 10000 | 4 | ranking | 274.75 | 450.81 | 808.71 | 3.17 | 0 |

The 100 ms provisional balance p95 target was missed at 1,000 profiles. Purchase and aggregate report p95 were under 250 and 500 ms in the completed run. The two 503s and long tails warrant investigation. A small number of samples can move these percentiles sharply. Do not extrapolate chain capacity.

A separate stress check during unit tests used a fresh LoyaltyTests fixture per size, one member, one-point adjustment lots, an eight-day clock advance and one timed account transaction including commit. Expiring 100, 1,000 and 10,000 lots took 38.98, 263.01 and 2566.60 ms respectively. Each case produced one expiry per lot and zero availability. These are single observations. The largest exceeded the one-second writer acquisition budget for competing work. Before production evaluate bounded proactive expiry, preserve ordering and atomic spend checks, test fragmented debits and repeat under concurrent register load.

### Pending gates

Keep deployments blocked. Repeat on representative hardware with isolated and shared load, including physical NVR continuity and Linux regressions. Establish sustained disk, lock, memory and recovery budgets, test long-tail contention, native devices, assistive technology, network boundaries, power loss and off-host restoration. Review privacy, security, retention, licensing, economic policy and real operator procedures independently. Provider access, physical fulfillment, fiscal reconciliation, biometric clearance, labor review and a controlled pilot remain external. No claim of commercial readiness.
