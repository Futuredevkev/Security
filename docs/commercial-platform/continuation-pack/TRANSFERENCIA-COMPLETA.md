# Frigate Security complete continuity package

This directory preserves the original mandate, the nine complete phase prompts, scope map, sequence, integrity manifest, and a snapshot of the coordination state. The repository and its current phase handoffs remain the live source for implementation and test status.

## Source of truth

1. Current Git branch, commits, and working tree.
2. Current technical handoffs and requirement matrix under docs/commercial-platform, especially implementation-sequence.md and adaptive.md.
3. The complete phase prompts 01 through 09 in this directory.
4. mandato-original.txt for traceability. Do not execute the former combined mandate. Its work is divided into the nine phases.

estado.json is a historical coordination snapshot. Its Windows paths and chat identifiers refer to the previous computer. They are not paths on the laptop, and they are not a substitute for current Git status or repository handoffs.

## Update the existing laptop clone

Do not assume a drive letter or repository path. Run the following from the already-open repository:

    git status -sb
    git remote -v
    git fetch origin

If codex/adaptive-learning already exists locally, switch to it and use git pull --ff-only. If it does not exist, use git switch --track origin/codex/adaptive-learning. Preserve and inspect any existing edits or divergent commits before proceeding. Do not reset, clean, overwrite, or discard local work.

Verify that HEAD includes checkpoint 088975417c20c991bfba5f18db083609f29da737. That checkpoint contains the seven files that had been pending locally. It is a transfer checkpoint, not the closure of phase 07.

## Current work

Continue only phase 07 on codex/adaptive-learning. Read 07-adaptive-learning.md in full and review the current repo handoffs and requirement matrix. Phase 07 includes its original four learning workflows and ten additions A01 through A10. The latest actual progress and gaps are in docs/commercial-platform/implementation-sequence.md and docs/commercial-platform/adaptive.md. Keep those records current so future context compaction preserves the work.

Do not begin phase 08 until phase 07 has a verified local closure. Then continue phases 08 and 09 using their full prompts, with each phase on its own branch from its verified parent.

Respect AGENTS.md, project architecture, component ownership, permissions, privacy, resource limits, accessibility, and existing UI style. Use a single writer. Do not publish, deploy, merge into the stable branch, use real personal data or financial operations, connect physical devices, or perform physical actions. Distinguish local test evidence from field validation. Preserve all existing work.

At completion, report full parent and final commit hashes, branch, tests and results, the updated handoff, and remaining external validation. Use the exact marker CIERRE LOCAL VERIFICADO 07/09 only after every applicable local requirement has been implemented and verified.
