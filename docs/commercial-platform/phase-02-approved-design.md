# Phase 2 Business Insights approved design

This document is the portable implementation handoff for phase 2. The owner
approved the complete scope, all nine functional blocks, and acceptance
criteria F2-01 through F2-50. Implement this phase on
`codex/phase-02-business-insights` only.

## Scope

1. Access configuration and zones
2. Observation processing
3. Directional entry and exit engine
4. Occupancy and reconciliation
5. Estimated visits and dwell time
6. Historical aggregations and indicators
7. Commercial dashboard
8. Reports and exports
9. Quality, accuracy, performance, and validation

The implementation is local and optional. It must consume normalized person
observations through the existing commercial adapter. It must not modify
Frigate video processing, detections, recordings, security alerts, or the
stable checkout. It must not use facial recognition, customer registration,
POS data, audio, images, recordings, license plates, or real data.

## Required implementation order

1. Contracts, package boundaries, and baseline tests.
2. Independent commercial migration, models, indexes, retention, and durable
   idempotency.
3. Versioned access configuration and authorized camera and zone mappings.
4. Bounded observation queue, temporal ordering, deduplication, and recovery.
5. Directional crossing state machine with incomplete and ambiguous sequences.
6. Occupancy state, anchors, audited corrections, and restart recovery.
7. Zone dwell and estimated visit measurements with incomplete evidence.
8. Incremental five-minute aggregates, historical rollups, and quality state.
9. Authorized Insights API with organization and branch isolation.
10. Dashboard, comparisons, heatmap, responsive states, and accessibility.
11. Reports, protected CSV export, print view, and calibration workflow.
12. Synthetic integration, browser, benchmark, recovery, privacy, and phase 1
    regression tests.
13. Evidence F2-01 through F2-50, documentation, handoff, and final review.

## Engineering decisions

- Reuse existing commercial authentication, authorization, organization,
  branch, audit, storage, and frontend conventions.
- Preserve access configuration revisions. Historical crossings retain the
  revision that produced them.
- Confirm a crossing, occupancy effect, and aggregate update transactionally.
- Treat a repeated identifiable observation as one commercial effect while
  allowing a legitimate re-entry after rearme evidence.
- Use five-minute aggregates as the initial historical resolution.
- Show data quality and coverage explicitly. Never interpret an event-free
  interval as proof that the camera was healthy.
- Mark physical accuracy and NVR coexistence as pending external gates when
  representative hardware is unavailable.

## Initial bounded limits

Queue 1,024 observations, 2,048 simultaneous tracks per installation, two
seconds ordering window, 120 seconds inactive-track expiry, batches of 100
writes, 250 ms batch wait, five-second active dashboard refresh, 50 default
rows, 100 maximum rows, 10,000 synchronous export rows, and one concurrent
export per installation. These are measurable defaults and remain
configurable where the existing conventions allow it.

## Acceptance criteria

F2-01 create, edit, disable, and version access points. F2-02 authorize camera
associations. F2-03 detect deterministic entries and exits. F2-04 suppress
retransmission duplicates. F2-05 preserve valid re-entries. F2-06 classify
ambiguous sequences without inventing crossings. F2-07 handle incomplete
tracks. F2-08 calculate occupancy from valid anchors. F2-09 audit corrections.
F2-10 calculate dwell with sufficient evidence. F2-11 provide hourly, daily,
weekly, and monthly indicators. F2-12 compare equivalent periods. F2-13
provide temporal heatmaps. F2-14 provide reports and exports. F2-15 provide a
separate calibration mode.

F2-16 persist crossings and aggregates consistently. F2-17 recover from
restarts without identifiable double effects. F2-18 detect disconnections and
coverage loss. F2-19 handle out-of-order observations. F2-20 enforce
configurable resource limits. F2-21 avoid blocking Frigate. F2-22 preserve
history across configuration changes. F2-23 verify commercial backup and
restore. F2-24 reconcile aggregates with reference crossings. F2-25 respect
timezone and business-day boundaries.

F2-26 isolate organizations. F2-27 isolate branches. F2-28 authorize reports
and exports. F2-29 persist no facial data. F2-30 make retention configurable
and verifiable. F2-31 audit configuration, calibration, and corrections.
F2-32 never expand NVR privileges automatically.

F2-33 match the existing Frigate visual language. F2-34 support desktop,
tablet, and mobile. F2-35 support English and Uruguayan Spanish. F2-36
support light, dark, and high-contrast modes. F2-37 provide loading, error,
empty, and degraded states. F2-38 provide accessible charts and tables. F2-39
test primary browser flows. F2-40 show no fictitious or misleading values.

F2-41 provide reproducible benchmarks. F2-42 query historical aggregates.
F2-43 validate memory and storage growth. F2-44 run phase 1 regressions.
F2-45 independently validate critical components. F2-46 update documentation
and continuity. F2-47 test disable and recovery procedures. F2-48 document
physical accuracy before commercializing the counter. F2-49 validate NVR
coexistence before production deployment. F2-50 review the complete diff and
organize local commits.

## Validation and restrictions

Use synthetic deterministic observations for automated validation, including
normal crossings, reversals, groups, duplicates, late and unordered events,
restarts, lost tracks, multiple cameras, multiple branches, configuration
changes, disabled accesses, and timezone boundaries. Record p50, p95, and p99
where performance is measured. Do not claim physical precision without human
reference counts on representative hardware. Do not run a development server,
Docker builds, deployment, merge, release, or push as part of implementation.

