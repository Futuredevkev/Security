# Project handoff

Discuss work in Spanish. Use American English in the repository. Read [AGENTS.md](../../AGENTS.md), [the project index](README.md), and the latest owner approvals. Preserve security automation and the NVR while building optional local Insights, Loyalty, and Team for Salto, Uruguay.

## Git and authority

- Original checkout: `D:\proyectos\Security`. Never develop on `feat/security-automation-suite`. Stable commit `b0c13d07b994d188eb19862dfce6f49ee99b9a3b` and annotated local tag `baseline/security-automation-suite-v1`. A local tag cannot replace an off-host backup.
- Original commercial worktree: `D:\proyectos\Security-Commercial`. The owner approved hybrid architecture, local phase 0 integration, and full phase 1 implementation. Integration branch `codex/commercial-platform` fast-forwarded to `2be6774f601b61c4cd8609d99ded06664b1e7393`, matching `codex/phase-00-architecture`.
- Integration branch: `codex/commercial-platform`. Phase 1 was integrated locally by explicit authorization at 4d8d598f2, followed by 60dc34e91 for checkout consistency and a documentation update. Recovery tag: `commercial/phase-01-integrated`. Commits ee2f98328 storage, dfc8a44f1 MQTT, 01551921a administration, b7a9e7f18 web, 9320765de diagnostics and deployment template, followed by documentation. Resolve the exact tip at resume time.

```powershell
git status --short --branch --untracked-files=all
git worktree list
git rev-parse HEAD
git log --oneline commercial/phase-01-integrated..HEAD
git diff --check commercial/phase-01-integrated..HEAD
```

## Project status

| Status | Scope |
| --- | --- |
| Complete | Phases 0 and 1 integrated locally. Available phase 1 checks repeated on integration. See [evidence](phase-01.md) for test counts, synthetic benchmarks, and review fixes. |
| Implemented | Independent FastAPI application, local SQLite revision 001, private setup, scoped operator grants and sessions, idempotent changes, audit, bounded MQTT 5 observer, diagnostics, bilingual React console, and recovery tools. No Frigate source changes. See the [runbook](foundation.md). |
| Partial | Representative performance and NVR regression evidence. Windows lacks the Unix resource module. No physical NVR, TLS broker, shared-host load trial, Linux service deployment, or real store data. |
| Blocked for production | Validate recording continuity, resource limits, Linux regressions, installation security, legal basis, licensing, retention, and restore objectives. Review preexisting alert risks separately before active use. |
| Integrated locally | Phase 2 Business Insights. See [runbook](insights.md) and [F2-01 through F2-50 evidence](phase-02.md). |
| Integrated locally | Phase 3 Customers. See [staff guide](customers.md) and [validation](phase-03.md). |
| Local branch | Phase 4 Sales and Loyalty. See [validation](phase-04.md) and the laptop mandate below. |
| Local branches | Phases 5, 7, 8 and 9 have synthetic records below. See the updated synthetic phase 6 scope below. |
| Pending | Representative validation, independent reviews and separate pilot and release authorization. Security hardening needs its own authorization. |

Keep the external-first adapter, existing Frigate visual language, independent permissions and data, voluntary QR, authoritative shared redemptions, and default-off biometrics. Preserve the [decisions](architecture.md) and [domain contracts](contracts.md). Commercial execution is optional. Do not start development servers, build Docker images, access real data, or publish without authorization.

## Phase 2 history on the laptop

On December 19, 2026 the owner clarified in the Business Insights implementation chat that the current desktop checkout was supplied for branch alignment. The D: drive and original worktrees are unavailable here. The active checkout is `C:\Users\proyector\Desktop\frigate`. Verified a clean starting tree at b0c13d07b and origin https://github.com/Futuredevkev/Security.git. Switched to track `origin/codex/phase-02-business-insights` and pulled with fast-forward only. Published base 291d641984b8d1df1fef8ef20dadcdf7989301c2 contains the portable design. Keep this work on `codex/phase-02-business-insights`. No remote update, merge, release, deployment, Docker build, development server, real data or NVR source edit.

Local commits in implementation order, followed by the handoff commit containing this record:

| Commit | Work |
| --- | --- |
| 19f168eab | Contracts, opt-in limits and baseline |
| b50fe67a8 | Commercial revision 002, scoped keys and retention |
| 6e6873193 | Owner access mappings and revisions |
| 84302a919 | Event-time buffer, deduplication and directional state |
| 4d2e69b26 | Transactional projections, occupancy, dwell, visits and calendar windows |
| 0596e13c6 | Commercial authorization and API |
| 6ee9666d7 | Console, calibration, reports, print and CSV |
| 7887a4dd5 | Integration tests, browser workflows and synthetic benchmark |
| 9d004366b | Review fixes, independent reference checks, offline cleanup and export revocation |
| a073f9270 | Operations guide and criterion-level evidence |
| 1d29dee56 | Initial phase 2 handoff and independent review baseline |
| 66b0674cb | Frame consolidation, MQTT loss boundaries, anchor readiness, missing visits and selected-access API with regression tests |
| 2e43773a6 | Selected-access labels and browser pagination regression |

Git had no configured identity. Local commits use the per-command identity Codex <codex@localhost>. No global identity was set. This checkout used a local Python 3.11 environment under `.git/p2`, extra NVR test packages under `.git/nvr`, and Node 24 with the npm CLI under `.git/package`. These are machine-local tools. Use the [portable commands](phase-02.md#reproduction) on another host.

## F2-45 independent review

The owner requested an independent agent review, fixes and local retesting. A second agent reviewed the changes from 291d64198 through 1d29dee56 and verified all five fixes on a second pass. F2-45 is complete for synthetic validation. See the [findings and regression cases](phase-02.md#independent-validation-f2-45). A conflicting frame no longer crosses a batch boundary. Queued evidence cannot span a known MQTT loss. The server rejects a new occupancy anchor while offline or recovering. Missing visits stay unknown and filtered reports retain the selected access label across pages. After frame commitment, late variants of the same camera, track and timestamp are ignored. This review did not establish physical accuracy or authorize production.

The rerun passed 51 commercial tests, 33 isolated alert regressions and 18 Chromium scenarios. Ruff, strict mypy, dependency, frontend lint, translation, format and production build checks passed. Synthetic p95 was 108.355 ms per 100-observation write and 337.582 ms per 10105-bucket historical read. Write p95 increased from 83.914 ms in the initial run. See [both measurements](phase-02.md#measurements) before drawing performance conclusions. No native memory, physical accuracy or coexistence result is implied. The extra WebSocket regression again stopped at the missing aiohttp import on Windows, which also lacks the Unix resource module. Phase 2 uses optional private settings and the independent commercial migration only. No dependency lock changes. Expected working state after this commit is clean with local commits only. Resolve the live tip and check for concurrent work before resuming.

```powershell
git status -sb
git branch --show-current
git remote -v
git rev-parse HEAD
git log --oneline 291d64198..HEAD
git diff --check 291d64198..HEAD
git diff --name-only 291d64198..HEAD
```

## Phase 2 approval history

The owner approved all nine blocks and all 50 criteria for implementation only. Repeat the NVR regressions on Linux and arrange separately authorized field and shared-host validation (F2-48 and F2-49). Follow the [validation gates](phase-02.md#remaining-gates) and [privacy register](privacy.md). Do not enable real collection, integrate, publish or start another phase without separate approval.

Before approaching context limits, update this handoff with progress, dirty files, tests, blockers, approvals, and the next safe action. The owner explicitly requests a fresh chat for each approved phase and before approaching compaction. Preserve access to the original engineering request, approved designs and all prior decisions. Record the source chat and current phase in the new chat, verify receipt, and transfer ownership exactly once. Transfer the commercial worktree path and current state, avoid concurrent writers, and verify live Git state before continuing.

The portable phase 2 specification is [phase-02-approved-design.md](phase-02-approved-design.md). It contains the implementation order, engineering decisions, limits, acceptance criteria, validation requirements, and restrictions. A local attachment from the original chat is not required.

## Phase 3 implementation history

The original request came from thread 01a28bf1-4e01-7d71-b6fb-6f4b52efada5. The owner requested phase 3 on the desktop after finishing phase 2 on the laptop. Thread 01a28c1b-6c9d-7e21-9daf-ad90fc6be2ac synchronized the commercial checkout by fast-forward and handed off once to the clean phase 3 session 01a28c6b-cded-7bc0-bf1e-2c73070ac7d2. Use D:\proyectos\Security-Commercial on this desktop. Laptop paths above are historical.

Verified clean phase 2 HEAD and remote tracking tip at 31bc0541e442e226c703e2e6935476017349dd51. Local implementation branch codex/phase-03-customers starts there. Before local integration, the commercial branch was at 4cb4aa6bd and the stable NVR branch remains at b0c13d07b. Resolve the current documentation tip and verify a clean working tree with git status -sb and git log --oneline 31bc0541e..HEAD. No merge, push, deployment, real data, Docker build or development server was authorized or performed for phase 3.

Schema 003, private customers flag off by default, branch-specific voluntary enrollment, separate visit permission, opaque cards, staff confirmations, search, rights and recovery are documented in [Customers](customers.md). See [commits, measurements and review](phase-03.md). Final local checks passed 58 commercial tests, 33 isolated alert tests and 24 browser scenarios. No known open synthetic test failure. Keep protected pre-upgrade backups. Restore closes active profiles. Reconcile deletions in isolation.

## Historical handoff for phase 4 design

The owner subsequently approved local integration of phases 2 and 3 and requested phase 4 design in a fresh chat. In the commercial worktree, codex/commercial-platform advanced by fast-forward from 4cb4aa6bd to 31bc0541e (16 commits), then to 25d7cb388 (6 commits). Both feature branches retain their original tips. The stable NVR branch remains at b0c13d07b. No push or deployment.

Only phase 4 design is authorized. Review the master engineering request, current implementation, roadmap, contracts, architecture, access, privacy, operations and prior validation. Present the proposed scope, design, alternatives, risks, measurable acceptance criteria, tests and rollback to the owner in Spanish. Preserve the visual language, voluntary identification, branch boundaries and authoritative financial transactions. Wait for explicit implementation approval before creating a branch or writing phase 4 code.

Linux validation, representative accuracy and coexistence (F2-48 and F2-49), physical QR trials, privacy clearance, publication and real-site work remain separate gates.

Local integration verification on Windows passed 58 commercial tests, 33 isolated alert tests, 24 Chromium scenarios, dependency checks, Ruff, strict mypy, ESLint, Prettier, translation parity, TypeScript and the production build. Commercial files match 25d7cb388 exactly. The integration follow-up only updates documentation and removes a trailing blank line. Local recovery tags commercial/phase-02-integrated and commercial/phase-03-integrated mark the phase 2 tip and the documented integration tip. These tags do not back up application data.

## Laptop continuation mandate, December 19, 2026

This section supersedes the historical phase 4 design restriction. In thread `01a28eea-7dda-7c61-81ff-a288668acf11` the owner requested completion of the local commercial project from phase 4 through phase 9 on this laptop. Preserve that thread and the prior history above. Current path is `C:\Users\proyector\Desktop\frigate`, project `69089396-d21e-42c0-9959-c9043ec09d0d`. Git 2.56.1.windows.2. The clean checkout initially tracked phase 2 at `31bc0541e`. Fetched from `https://github.com/Futuredevkev/Security.git` and switched to track `origin/codex/phase-04-sales-loyalty` at the exact owner checkpoint `dc58b7d6524d84c07bc0707814411de42ac22db9`. Stable branch remained at `b0c13d07b`. No D: worktree is needed.

The owner explicitly approved each of the following local scopes in this thread. These approvals cover implementation and sequential local phase branches only. Keep all external gates open until evidence is available.

| Phase | Authority and limits |
| --- | --- |
| 4 | Resume existing checkout, finish local validation and document sales and loyalty. |
| 5 | CSV/XLSX, human-reviewed OCR, provider contracts, offline synchronization with retries and reconciliation. Local simulations only. Keep real connections pending. |
| 6 | Conditional only. No documented legal or technical clearance. Record a blocked decision at the phase 5 handoff and skip implementation unless both gates are independently met. Keep biometrics off. No branch for unapproved biometric development. |
| 7 | After local phase 5 closure and recording the phase 6 block, implement deterministic metrics, trends, recommendations, retention, campaign drafts, reports and assisted queries with verifiable provenance. No external AI, sending, arbitrary SQL or autonomous irreversible actions. |
| 8 | Synthetic credentials, goals, attribution, incentives, audit and appeals. Labor review remains mandatory before real personnel use. |
| 9 | Local integrated regression, accessibility, load, optimization, migrations, recovery and manuals. Pilot and production remain blocked. |

The owner explicitly authorized a second agent for independent read-only review of each phase before closure. Use a single writer. For every phase read AGENTS.md and all versioned commercial documents, inspect Git state and verify the exact parent. Implement, test, address findings, document acceptance criteria, commits, risks, recovery and pending evidence. Commit locally and verify a clean tree. Create the next approved branch directly from the final phase commit without merging or moving any earlier branch. Start a fresh local Codex thread for that phase with the final hash, branch, path, owner mandate, source thread and handoff. Verify receipt once and transfer exclusive ownership. Do not run concurrent writers or lose earlier chats. The receiving thread continues this sequence through phase 9.

Use Uruguayan Spanish with the owner and American English for code, comments and documentation. Preserve independent commercial UI, i18n, tenant and branch boundaries, audit, privacy, idempotency, recovery and resource limits. Never modify Frigate, security_alerts or the stable branch. No integration, publication, real data, Docker, development servers, deployment or external services. No fabricated measurements, field results, legal conclusions or real integrations. Use synthetic data and the production bundle with the in-process test bridge. Use per-command Codex <codex@localhost> for local commits, as in phase 2. No global identity changes.

The laptop has a Python 3.11 test environment under `.git/p2/Scripts`, isolated alert dependencies under `.git/nvr`, Node 24 and npm via `node .git/package/bin/npm-cli.js`. Resolve the CLI and COMMERCIAL_PYTHON to absolute paths before entering commercial/web. Limit PYTHONPATH for NVR fixtures to the isolated alert check. Keep logs outside tracked files.

## Phase 4 laptop checkpoint and transition

From the integrated phase 3 record `0e0ebb06d`, the published history contains `c62108d59` for ledger, rules and migrations, `508107b79` for registers, reports, verification and portal services, `6884d209e` for staff and customer interfaces, and `dc58b7d65` for the synthetic benchmark. Local commits on `codex/phase-04-sales-loyalty` follow.

| Commit | Evidence |
| --- | --- |
| f76ed3a28 | Independent review fixes, closed-link index 007, branch reattachment and interrupted-response regression cases. |
| 27c845c07 | Process loss before and after commit, same-key recovery under contention, foreign owner denials and 100-profile benchmark stage. |
| 6a55f526f | Bounded retries and explicit 503 counts for the load fixture. No application timeout increase. |

Local checks passed 92 commercial tests, 33 isolated alert tests, 42 Chromium
scenarios, pip check, Ruff, strict mypy, npm ci, ESLint, Prettier, locale
parity, TypeScript and both production builds. Upgrade checks from commercial
schema 003 and 006 passed. The full Linux NVR suite remains pending.

See the [phase 4 evidence](phase-04.md) for criterion coverage, test conditions, performance misses and recovery. No dependency lock changes. Staff sales and customer features remain opt-in. An independent reviewer confirmed the two fixes on a second pass. The benchmark completed through 10,000 profiles with two 503 retries. Keep slow account reads, long-tail writer contention and deep lot expiration on the phase 9 optimization list. Require representative host tests, physical trials, privacy and legal review, Linux regressions, recovery objectives and separate release approval. No production acceptance.

The documentation commit containing this record is the phase 4 branch tip. Resolve its hash with `git rev-parse codex/phase-04-sales-loyalty`. Phase 5 starts at that exact commit on `codex/phase-05-integrations`. Verify a clean tree and equal tips before the first phase 5 edit. Keep phase 4 intact. Start by reviewing [contracts](contracts.md), [operations](operations.md), [sales](sales.md), [privacy](privacy.md) and the approved phase 5 scope above. Keep imported economics behind the same authoritative transaction, identity and duplicate controls as manual operations.

## Phase 5 laptop checkpoint and phase 6 decision

Verified clean phase 5 start at phase 4 tip 532b26e8b66e42ee73c458a11dfd3454ec25710f.
Local commit 807aef6a6 adds migration 008, synthetic CSV/XLSX, reviewed OCR
text, provider v1, durable local retries, reconciliation, UI, locales and tests.
The documentation commit containing this record is the final phase 5 tip.
Resolve with git rev-parse codex/phase-05-integrations.

[Phase 5 criteria, recovery and risks](phase-05.md) record 95 passing commercial
tests, targeted retests, schema upgrade, static checks, production builds and
three browser scenarios. Independent review verified the fixes. Local synthetic
scope only. No supplier, hardware, legal, pilot or production acceptance.

Phase 6 is blocked. Neither independent legal nor technical authorization for
biometrics is documented. Keep biometrics off. No phase 6 branch or implementation.

Start codex/phase-07-commercial-intelligence directly at the final phase 5 tip.
Follow the owner mandate above through phase 9. Use deterministic local data
and verifiable provenance only. Keep imported sales on the existing ledger.
Exclude unposted batches from revenue. Preserve all preceding branches.

## Phase 7 laptop checkpoint

Verified clean start at 5dae83c33351db759ee806ab4b9314e0762d8eb6.
Commit 8797f02e8 adds deterministic sales comparisons, recommendations,
retention, draft templates, guided questions, audited provenance and tests.
See [phase 7](phase-07.md) for criteria, limits, independent review, risks,
recovery and pending external evidence. Local checks passed 96 commercial
tests, three targeted retests, static and locale checks, both production
builds and three browser profiles twice. No migration or dependency changes.

The documentation commit containing this record closes phase 7. Resolve it
with git rev-parse codex/phase-07-commercial-intelligence. Start
codex/phase-08-team directly at that tip. Follow the owner mandate above
through phase 9. Keep phase 6 blocked. Use synthetic staff credentials only,
explicit attribution, reviewed goals, reconciled incentives and auditable
appeals. Real employee use requires labor review. No pilot or production.

## Phase 8 laptop checkpoint

Verified clean start at f2470c199972b1cd1c3966560e7d20170ba4b2b6.
Local commit 1ae9551bc adds migration 009, optional synthetic Team,
register-scoped goals, claims, recognition, appeals, UI and tests.
See [phase 8](phase-08.md) for acceptance, review, recovery and limitations.
97 commercial tests passed, plus the revised Team test, migration check,
static checks, both builds and three Chromium profiles. Labor review remains
mandatory before any real personnel use. Keep phase 6 blocked.

The documentation commit containing this record closes phase 8. Resolve
with git rev-parse codex/phase-08-team. Start codex/phase-09-validation at
that exact tip. Follow the laptop mandate above through final local regression,
accessibility, load, optimization, migrations, recovery and manuals. Include
the phase 4 latency risks and Team in validation. Preserve every previous
branch. No pilot, production or further transfer after phase 9.

## Phase 9 final laptop checkpoint

Verified clean start on codex/phase-09-validation at the unchanged phase 8
tip b80fb16257d20dda53e861bf4d551341e7d571cd. Local commit cff491c3d
optimizes expiry and fragmented debit processing and adds regression
coverage. The documentation commit containing this record closes the
local sequence. Resolve it with git rev-parse codex/phase-09-validation.
No integration, push or further transfer.

See [phase 9 criteria and measured results](phase-09.md) and the
[installation and support manual](support.md). Final evidence includes
100 commercial tests, 33 isolated alert tests, 48 Chromium scenarios,
three strengthened Team retests, static checks, both production builds,
upgrades from 001 through 008 and isolated recovery. Independent review
verified the Team correction and ledger changes. Schema stays at 009.
For recovery preserve both copies, restore a matching snapshot separately,
verify revoked access and frozen sales, then reconcile later operations,
rights and Team appeals before any authorized resumption.

Sales completed through 10,000 profiles with three resolved 503 retries.
An overlapping customer run stopped on 503. The isolated rerun reached
100,000 profiles. Ranking and Insights history missed latency targets.
Writer contention, hardware and Linux regression, field accuracy,
accessibility, independent recovery and policy reviews remain open.
Keep phase 6 blocked pending legal and technical approvals. No real staff,
biometrics, pilot, deployment or production. Preserve all prior branches.

## Follow-up authorization after phase 9

The owner requested a synthetic performance follow-up from 91a47cbdb
on codex/phase-09-validation. Commit c2730bc34 improves ranking,
Insights history and local writer coordination. See the
[updated validation record](phase-09.md#performance-follow-up-after-91a47cbdb).
Schema 009 and dependencies are unchanged. Roll back this optimization
by stopping commercial processes and using the previous matching release.
Preserve a consistent backup and verify pending receipts before reopening.

The owner then explicitly requested implementation of phase 6 in a new
chat and retained responsibility for legal clearance. This supersedes
the prior no-development and no-transfer decisions for local synthetic
development only. No legal or independent technical approval is recorded.
Start codex/phase-06-synthetic at the clean final follow-up commit after
checking the parent. Keep the existing single-writer and local-only rules.

Implement optional voluntary one-to-one assistance with synthetic
fixtures only, disabled by default. Keep customer consent, templates,
permissions, retention, deletion, audit and restore behavior separate
from security. Preserve equivalent QR access. Never authorize an economic
operation from a biometric match alone. Validate synthetic error scenarios
and resource limits. Clearly identify simulations. No real capture,
real identities, security galleries, external services, pilot or release.
Require independent legal and technical clearance before any real capture
or field trial. Do not treat this request as evidence of either approval.

## Phase 6 synthetic laptop checkpoint

The clean starting branch codex/phase-09-validation was at
a6a4e5d5edef33a3f4dd83f731971f0f352a4244. The direct child branch
codex/phase-06-synthetic contains implementation commit fb3d079e4
and the documentation commit containing this record. Resolve the final
hash with `git rev-parse codex/phase-06-synthetic`. No merge or publication.

See the [operator exercise and validation record](phase-06.md). Schema
010 isolates random test fixtures. There are no new dependencies. Enable
customers and synthetic_assistance only with isolated synthetic data.
The optional staff flow requires a fixed QR card and separate consent.
The simulation accepts six fixed cases and issues no proof. The existing
QR, visit, portal and economic paths retain their independent checks.
A positive simulation with a funded account could not authorize redemption.

Local regression passed 110 commercial unittest cases and 51 Chromium
scenarios across desktop, tablet and mobile with the production bundles
and in-process bridges. Dependency checks, Ruff lint and format, strict
mypy, locale parity, ESLint, Prettier, TypeScript and both builds passed.
The final same-application refinement to the redemption test also passed
separately. The synthetic workload measured 66.85 ms p95 over 100 checks.

Independent read-only review identified cross-branch expiry cleanup,
retention after the tenth check, rotating QR ambiguity, administrator
history exposure and ambiguous withdrawal text. The follow-up verified
corrections. A further review prompted a same-application test with sales
and the simulation enabled together. Its focused rerun passed.

Stop staff and portal before recovery. Backups can contain test fixtures.
Use the supported restore to a new private path. Verify no templates,
inactive profiles, invalid sessions and frozen sales, then reconcile
independently. Disable and restart staff to purge all live templates.
For rollback preserve the upgraded copy and pair a consistent pre-upgrade
009 backup with the matching code and both bundles. Physical erasure,
clock integrity, independent restore drills, sustained resource limits,
real error rates, model licensing and field performance remain unresolved.

The owner retains responsibility for obtaining legal clearance. Both
legal and independent technical approval remain pending before any real
capture or pilot. The synthetic code review confers neither. No approval
for real data, deployment, integration, publication or another phase.

## Phase 10 | Local usability and camera readiness

The owner authorized local testing with Docker and webcams, synthetic
users, UI fixes, branches and additional chats. The separate review
chat was read-only. Started clean at 1707ab193. Local branch
codex/phase-10-camera-readiness contains d348c9908 for the console and
portal and d3a410e88 for the walkthrough and regression coverage.
Resolve the documentation tip with git rev-parse codex/phase-10-camera-readiness.
See [evidence, demo instructions and recovery](phase-10.md).

110 commercial tests, 51 Chromium scenarios, the walkthrough smoke test
and 499 selected Linux tests passed. Two generated video streams produced
the expected synthetic zone counts. Only HD WebCam was present. USB
Camera was disconnected and the interactive diagnostic returned no
physical video measurements. Repeat with both devices, then validate
the actual authorized NVR and MQTT path, recording continuity and resource
budgets. No real personnel or customer data, biometric capture, deployment,
publication or stable branch change. Field and release gates remain open.

### Phase 10 usability follow-up and local continuation

Commit ffaef0965 covers all six review findings. See [focused results](phase-10.md)
for the 15 passing browser checks. Screen reader speech remains unverified.

The owner authorized local work through phases 11 to 13. Keep the review
thread read-only. Use separate branches from the verified local tip.
Keep stable and Frigate source unchanged. No publication, customer site
deployment, real personal records or real biometric capture.

- Phase 11. Measure physical camera availability and capture in an empty
  scene. Exercise local Frigate, detection, counting, MQTT, recording
  continuity, CPU, memory and storage. Report physical and simulated
  results separately. Use synthetic sources wherever devices are missing.
- Phase 12. Test reproducible installation, security, stability, backups,
  recovery and distribution readiness locally.
- Phase 13. Rehearse a local pilot with fictional data, fix issues and
  document remaining field checks before commercial use.

Continue independent work during hardware blockers. The owner handles
legal review separately. Local results do not clear release gates.

## Phase 11 | Local integration

Source thread 01a28f09-a98c-7bc2-82d8-73f815fd268c transferred exclusive
writing through phase 13. Clean parent 66c17ebd3. Branch
codex/phase-11-local-integration contains c641dfb35 and this handoff.
See [physical and synthetic evidence](phase-11.md). The HD camera worked
below real time. The owner reported the USB camera broken. CPU saturation
and skipped processing remain blockers despite complete short recordings.
The isolated Compose project was removed. No host media or private settings
were used. Roll back by returning to the prior commercial revision.
Keep all physical and field gates open.

## Phase 12 | Installation and recovery

Clean parent 0f4c8db30. Branch codex/phase-12-local-readiness contains
ea92d8b46 and this documentation and shared-input correction. See
[installation, archive digest and recovery](phase-12.md). The new Python
environment passed the existing 110 cases plus two separate packaging
checks. Both extracted rehearsals passed. The offline frontend build
requires shared themes and fonts. Temporary local evidence and unsigned
candidate12.zip are under .git/clean12 on this laptop. No service was
installed. Return to the prior commercial revision for rollback. Preserve
matching backups. Independent host recovery and release review remain open.

## Phase 13 | Fictional pilot

Clean parent d59a4043a952476696e7c63123c78df33869c833. Local branch
codex/phase-13-local-pilot contains 0dd19701e and this handoff. Resolve
the final tip with git rev-parse codex/phase-13-local-pilot. See the
[pilot, recovery boundary and field checklist](phase-13.md). The new shift
regression passed. Six desktop scenarios passed twice, including the
clean build. The restored copy was internally consistent but missing
125.50 from a later receipt. Keep intake frozen pending independent review.
The temporary fixtures were discarded. No service or schema change.

The local sequence ends here. No push, integration, field deployment or
stable branch change. No Frigate or security alert source changes. Leave
the existing demo separate. Preserve the phase branches and matching
snapshots. Hardware throughput, dual physical capture, actual detector
counts, sustained storage and independent recovery remain open.

## Local CPU follow-up

Branch codex/local-cpu-tuning started clean at 362d2a5ff. Commit e8a7f8e50
adds isolated profiles, the video-only probe and rate checks. See the
[measurements and rollback](cpu-tuning.md). OpenVINO CPU is the new lab
default. The extended two-channel test passed at 5 fps. The authorized
HD camera delivered 300 frames at 10 fps in 30 seconds independently of
the NVR. Nominal 30 fps remains unreliable. Ten lab and MQTT unit tests,
Ruff, strict mypy and the live synthetic observer passed. The lab was
removed. No host tuning, stable branch or production changes. Recheck
accuracy, dual physical capture, competing load and a full shift before
selecting a deployment profile.

## Desktop workstation follow-up

Branch codex/desktop-rtx4060 started at d0bf12281. See the
[desktop measurements and rollback](desktop-rtx4060.md). The Ryzen
workstation passed the two-channel software decoding checks. NVIDIA
decoding is experimental after three recording continuity failures.
The authorized USB test used a null sink only. The 117 commercial tests
passed. Chromium passed 53 scenarios initially and the remaining one
on retry. The disposable lab was removed. No stable, production or
Frigate source changes. Continue sensor integration in a separate
branch with simulated inputs, preserving the security boundaries.
