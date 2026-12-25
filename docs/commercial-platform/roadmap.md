# Delivery gates

Each phase needs explicit scope approval before branch creation and separate integration permission afterward. Acceptance requires working behavior, tests, performance evidence, privacy review, recovery, documentation, and an independent critical review. Report failures and missing evidence.

## Phase 1 commercial foundation

**Approved and implemented on a separate branch.** Branch `codex/phase-01-commercial-foundation` starts at integrated phase 0 commit 2be6774f6. See the [validation record](phase-01.md) for evidence, remaining gates, and integration status.

| Deliverable | Acceptance evidence |
| --- | --- |
| Optional local process | Independent configuration, startup validation, shutdown deadlines, readiness, and disable procedure. Start offline with no NVR. Fail invalid configuration safely. No changes to NVR startup, API, storage, or defaults. |
| Storage | Compare Peewee with SQLAlchemy 2 and Alembic for atomic writes, migration support, packaging, and portability. Record selection before adding dependencies. Implement dedicated SQLite storage, scoped constraints, versioned migrations, and tested backup and restore. Inject interrupted migrations and write contention. |
| Organization model | Manage organizations, businesses, branches, installations, and registers. Validate parent ownership and defaults for UYU and America/Montevideo. Demonstrate two isolated test organizations with colliding resource IDs. |
| Staff and API | Provide secure first-owner setup, local authentication, revocable sessions, scoped grants, versioned FastAPI contracts, bounded cursor lists, safe errors, and audited administrative mutations. Verify unauthorized requests, stale grants, repeated writes, and cross-branch access. |
| Adapter | Consume an explicitly enabled authorized MQTT source with bounded payloads and queue, projection, version checks, loss signals, and reconnect behavior. Verify disabled operation, malformed input, duplicates, and broker outage using fixtures and an isolated test broker. No counting or NVR commands. |
| Administration UI | Working setup, sign-in, organization and branch management, installation and register configuration, staff permissions, health and audit views. Apply the [interface contract](interface-and-access.md). Compare screenshots to current Frigate in light and dark themes on desktop and mobile. Check keyboard use, focus, loading, errors, empty states, English and Spanish. |
| Operations | Enforce resource ceilings, sanitize logs, expose health and bounded diagnostics. Document install, disable, and recovery. Compare NVR baseline and commercial failure scenarios on authorized representative equipment. Mark hardware-dependent gates pending if unavailable. |

Use Python unittest, Ruff, type checks, API integration and contract tests, frontend lint, production build, translation checks, and Playwright as applicable. Run existing NVR regression tests in a compatible environment. Use isolated fixtures and no real store data. No direct development server or Docker builds without authorization. If Frigate endpoints or configuration ever change, use the official generators and verify WebSocket classification.

Principal risks are shared-host starvation, MQTT gaps, browser trust leakage, and database contention. Measure and inject faults from the first phase. Disable by stopping only the commercial service and disconnecting its adapter. Preserve data and follow [recovery](operations.md).

## Subsequent phases

| Phase | Scope and exit gate |
| --- | --- |
| 2 Insights | Crossings, occupancy, dwell, incremental dashboards, comparisons, exports, and quality indicators. Require labeled validation and visible gaps. |
| 3 Customers | Voluntary registration, search, QR, consent, verified visits, and rights workflows. Demonstrate revocation and isolation without biometrics. |
| 4 Sales and loyalty | Manual checkout, returns, ledger, rules, tiers, rewards, redemptions, private rankings, segmentation, portal, and reconciliation. Validate concurrent retries and crash recovery with zero duplicate economic effects. First major commercial validation. |
| 5 Integrations | CSV/XLSX, reviewed OCR, provider contracts, offline sync, and real authorized POS connections. Prove resumability and reconciliation. Label simulations. |
| 6 Optional biometric assistance | Requires separate legal and technical clearance. Demonstrate consent, fallback, error rates, removal, and resource isolation. Later modules must work without it. |
| 7 Commercial AI | Authorized deterministic metrics, trends, recommendations, retention, campaigns, reports, and assisted queries. Verify numeric provenance, privacy, and cost. Exclude arbitrary SQL and autonomous irreversible actions. |
| 8 Team | Employee credentials, fair targets, reconciled outcomes, incentives, audit, and appeals. Require labor review and clear attribution. |
| 9 Production | Integrated regression, accessibility, load, upgrade, restore, installation, support manuals, and controlled pilot. Release only with recorded evidence and accepted residual risks. |

Separate security alert hardening requires its own scope and approval before an active alarm pilot. Follow the [risk register](repository-audit.md).
