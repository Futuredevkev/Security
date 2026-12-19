# Project handoff

Discuss work in Spanish. Use American English in the repository. Read [AGENTS.md](../../AGENTS.md), [the project index](README.md), and the latest owner approvals. Preserve security automation and the NVR while building optional local Insights, Loyalty, and Team for Salto, Uruguay.

## Git and authority

- Original checkout: `D:\proyectos\Security`. Never develop on `feat/security-automation-suite`. Stable commit `b0c13d07b994d188eb19862dfce6f49ee99b9a3b` and annotated local tag `baseline/security-automation-suite-v1`. A local tag cannot replace an off-host backup.
- Commercial worktree: `D:\proyectos\Security-Commercial`. The owner approved hybrid architecture, local phase 0 integration, and full phase 1 implementation. Integration branch `codex/commercial-platform` fast-forwarded to `2be6774f601b61c4cd8609d99ded06664b1e7393`, matching `codex/phase-00-architecture`.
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
| Pending | Phase 2 implementation and verification, separate integration approval, and phases 3 through 9. Security hardening needs its own authorization. |

Keep the external-first adapter, existing Frigate visual language, independent permissions and data, voluntary QR, authoritative shared redemptions, and default-off biometrics. Preserve the [decisions](architecture.md) and [domain contracts](contracts.md). Commercial execution is optional. Do not start development servers, build Docker images, access real data, or publish without authorization.

## Next action

The owner approved all nine functional blocks and all 50 acceptance criteria for phase 2. The clean worktree and tagged parent were verified. Current branch codex/phase-02-business-insights was created from commercial/phase-01-integrated at 4cb4aa6bdd92b6a9e44f093b02d947ecab0d565a. Continue implementation in the dedicated phase 2 chat. Track F2-01 through F2-50 individually. Keep physical validation gates pending until demonstrated. Integration requires separate authorization. The proposed design uses a versioned access mapping, a bounded consumer of normalized observations, durable deduplication, quality-aware aggregates, and an independently validated pilot. Do not modify Frigate or enable real data collection without the required authorization.

Before approaching context limits, update this handoff with progress, dirty files, tests, blockers, approvals, and the next safe action. The owner explicitly requests a fresh chat for each approved phase and before approaching compaction. Preserve access to the original engineering request, approved designs and all prior decisions. Record the source chat and current phase in the new chat, verify receipt, and transfer ownership exactly once. Transfer the commercial worktree path and current state, avoid concurrent writers, and verify live Git state before continuing.

The portable phase 2 specification is [phase-02-approved-design.md](phase-02-approved-design.md). It contains the implementation order, engineering decisions, limits, acceptance criteria, validation requirements, and restrictions. A local attachment from the original chat is not required.
