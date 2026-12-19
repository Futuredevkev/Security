# Project handoff

## Resume here

Work in Spanish with the owner. Use American English in the repository. The goal is a local-first Security, Insights, Loyalty, and Team platform for Salto, Uruguay. Preserve the current NVR and security automation. Read [the index](README.md), the root [agent instructions](../../AGENTS.md), and the latest user approvals before acting.

- Original checkout: `D:\proyectos\Security`. Leave `feat/security-automation-suite` untouched.
- Commercial worktree: `D:\proyectos\Security-Commercial`.
- Stable commit: `b0c13d07b994d188eb19862dfce6f49ee99b9a3b`. Annotated local tag: `baseline/security-automation-suite-v1`.
- Integration: `codex/commercial-platform`, still at the stable commit at phase 0 close.
- Current phase branch: `codex/phase-00-architecture`. Local commits `de578767a` (audit, reuse, interfaces), `c2999493b` (design and gates), and the index and handoff commit. Resolve the exact tip and confirm the range rather than assuming these references have remained unchanged.

```powershell
git status --short --branch --untracked-files=all
git worktree list
git rev-parse HEAD
git log --oneline baseline/security-automation-suite-v1..codex/phase-00-architecture
git diff --check baseline/security-automation-suite-v1..codex/phase-00-architecture
```

## State at phase 0 close

| State | Evidence or dependency |
| --- | --- |
| Complete | User approved hybrid architecture and recommendations. Local recovery tag and worktree created. Three specialist reviews covered security automation, vision signals, and platform access. Phase 0 changes are confined to this directory. |
| Accepted design | Independent modular service, external adapter first, independent storage and permissions, voluntary QR, local operation, authoritative shared redemptions, gated biometrics. Follow the current Frigate visual language on desktop and mobile. See [ADRs](architecture.md) and [interfaces](interface-and-access.md). |
| Partial | Static audit, initial market research, and privacy screening. No field validation. Role mapping, performance targets, and ORM selection need phase-specific validation. |
| Pending | Integration of phase 0 and scope approval for phase 1 are separate decisions. Phases 1 through 9 have no implementation. Security hardening is separate. |
| Blocked for production | Representative hardware and pilot evidence, provider rights, legal review, model redistribution rights, backup drills, and relevant accuracy tests. These do not block documentation. |

No new runtime dependencies, configuration, API endpoints, migrations, database writes, UI changes, or deployed services. [Contracts](contracts.md) describe design intent only. Verification covers Git history, annotated tag target, branch isolation, documentation scope, whitespace, local link targets and line ranges, and table column counts. No runtime tests, build, or benchmarks. See [operations](operations.md) for rollback and test plans.

## Next action and continuity

Present the [phase 1 scope](roadmap.md) and request explicit local integration authorization separately. Do not merge, publish, or begin another phase without its approval. If authorized, verify a clean worktree and unchanged base, integrate locally, verify the tree and tests, record the stable integration commit, then create the phase 1 branch only if approved. Never overwrite unrelated work.

Before a context limit, update continuity with actual progress, dirty files, tests, blockers, decisions, approvals, and the next safe action. The owner requests a fresh chat when nearing compaction. Transfer this worktree path and current state to the new chat, avoid concurrent writers, and verify live Git state before resuming. Carry forward the full project goals and approval boundaries.
