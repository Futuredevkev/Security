# Validation, integration, and recovery

## Change control

Keep the original checkout on feat/security-automation-suite. Use the separate worktree for phase branches. Inspect status including untracked files and verify the approved parent before each phase. Never stash, discard, or combine unrelated work. Review the complete diff before local commits. Obtain separate authorization for each integration, publication, deployment, history rewrite, or destructive operation. Follow [contribution](../../CONTRIBUTING.md) and [AI](../../AI_POLICY.md) requirements for any upstream proposal, including prior discussion, human authorship and review. Do not post automatically.

After authorized integration verify the resulting tree, repeat relevant tests, record the stable commit, and branch only for the next approved phase. Before any shared change enumerate consumers, alternatives, impact, regressions, and reversal. Update the handoff with exact dependencies, configuration, migrations, results, and outstanding gates.

## Measurement protocol

Record commit, hardware, OS, accelerator, cameras, resolution, detection rate, data distribution, concurrency, warmup, duration, repetitions, and errors. Use authorized fixtures. Measure NVR alone, commerce disabled, normal load, overload, disconnected broker, full commercial volume, and recovery under equivalent inputs. Compare dropped frames, detection latency, recording continuity, alert delivery, CPU, RSS, disk latency, WAL growth, and network bytes. Set regression budgets against the observed baseline before approving a pilot. Stop on recording disruption.

Use bounded queues, workers, requests, retries, deadlines, page sizes, caches, imports, exports, and history. Document defaults, ceilings, and saturation behavior per feature. Track depth, oldest age, drops, freshness, lag, reconciliation errors, and last successful restore with bounded labels. Separate readiness from liveness and distinguish disabled, stale, degraded, and failed states.

| Workload | Evidence required |
| --- | --- |
| One local store | Offline startup and recovery with constrained resources. Test disk reservations and backup under writes. |
| Concurrent registers | Grow synthetic customer/movement pairs from 100/1,000 through 1,000/10,000 and 10,000/100,000. Measure p50, p95, p99, throughput, memory, lock waits, query plans, and retry rates. |
| Chains | Evaluate 100,000/1,000,000 and 1,000,000/10,000,000 only on suitable test infrastructure. Replay partitions, duplicate and delayed sync, clock changes, and simultaneous debits. |
| Multiple organizations | Test colliding identifiers, warm caches, revocation, exports, background work, per-tenant quotas, and noisy neighbors. Require zero cross-scope disclosures. |

Initial local p95 targets for later phases are 100 ms for balance, 150 ms for customer search, 250 ms for a sale, and 500 ms for aggregate dashboards. Validate against representative hardware. For crossings, compare labeled human counts by entrance, direction, lighting, crowding, and occlusion. Report precision, recall, F1, sample size, ambiguity, interval error, coverage, and occupancy drift. A proposed F1 target of 0.95 per direction requires field evidence. See the phase records for synthetic measurements. Representative validation remains open.

## Recovery

Phase 0 changes only private documentation. Leave the commercial worktree idle to disable development. Confirm the annotated tag with the following read-only checks.

```powershell
git cat-file -t baseline/security-automation-suite-v1
git rev-parse 'baseline/security-automation-suite-v1^{commit}'
git rev-parse feat/security-automation-suite
git worktree list
```

Both commits must match the [baseline](repository-audit.md). For isolated inspection, after checking the target directory is unused, a new detached worktree can be created from the tag. Do not reset the existing checkout. The local tag shares the same Git object store and cannot survive loss of that disk by itself.

For future runtime releases, back up code, protected configuration, secrets, and each database independently. Use a consistent SQLite backup with WAL-aware tooling. Define acceptable data loss and recovery time with the operator before live rollout. Encrypt copies, restrict access, and test restoration off-host. Preserve recording capacity separately.

Before migration verify versions, space, snapshot integrity, and rollback compatibility. Rehearse upgrades on synthetic and representative authorized copies. On failure stop commercial intake, preserve the failed state and subsequent transactions, restore to an isolated location, verify schema, integrity, foreign keys, scope, counts, ledger totals, pending jobs, and revoked identities. Reconcile newer operations and uncertain deliveries before switching service. Record elapsed time and loss. Never replace live data automatically or replay external actions blindly.
