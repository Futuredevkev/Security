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

## Current state

| Status | Scope |
| --- | --- |
| Complete | Phases 0 and 1 integrated locally. Available phase 1 checks repeated on integration. See [evidence](phase-01.md) for test counts, synthetic benchmarks, and review fixes. |
| Implemented | Independent FastAPI application, local SQLite revision 001, private setup, scoped operator grants and sessions, idempotent changes, audit, bounded MQTT 5 observer, diagnostics, bilingual React console, and recovery tools. No Frigate source changes. See the [runbook](foundation.md). |
| Partial | Representative performance and NVR regression evidence. Windows lacks the Unix resource module. No physical NVR, TLS broker, shared-host load trial, Linux service deployment, or real store data. |
| Blocked for production | Validate recording continuity, resource limits, Linux regressions, installation security, legal basis, licensing, retention, and restore objectives. Review preexisting alert risks separately before active use. |
| Integrated locally | Phase 2 Business Insights. See [runbook](insights.md) and [F2-01 through F2-50 evidence](phase-02.md). |
| Integrated locally | Phase 3 Customers. See [staff guide](customers.md) and [validation](phase-03.md). |
| Pending | Representative validation and implementation of phases 4 through 9. Security hardening needs its own authorization. |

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

## Current handoff for phase 4 design

The owner subsequently approved local integration of phases 2 and 3 and requested phase 4 design in a fresh chat. In the commercial worktree, codex/commercial-platform advanced by fast-forward from 4cb4aa6bd to 31bc0541e (16 commits), then to 25d7cb388 (6 commits). Both feature branches retain their original tips. The stable NVR branch remains at b0c13d07b. No push or deployment.

Only phase 4 design is authorized. Review the master engineering request, current implementation, roadmap, contracts, architecture, access, privacy, operations and prior validation. Present the proposed scope, design, alternatives, risks, measurable acceptance criteria, tests and rollback to the owner in Spanish. Preserve the visual language, voluntary identification, branch boundaries and authoritative financial transactions. Wait for explicit implementation approval before creating a branch or writing phase 4 code.

Linux validation, representative accuracy and coexistence (F2-48 and F2-49), physical QR trials, privacy clearance, publication and real-site work remain separate gates.

Local integration verification on Windows passed 58 commercial tests, 33 isolated alert tests, 24 Chromium scenarios, dependency checks, Ruff, strict mypy, ESLint, Prettier, translation parity, TypeScript and the production build. Commercial files match 25d7cb388 exactly. The integration follow-up only updates documentation and removes a trailing blank line. Local recovery tags commercial/phase-02-integrated and commercial/phase-03-integrated mark the phase 2 tip and the documented integration tip. These tags do not back up application data.
