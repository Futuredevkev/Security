# Architecture and decision records

Accepted in phase 0. The diagrams describe planned boundaries.

```mermaid
flowchart LR
  subgraph Security
    N[Frigate NVR] --> S[Security alerts]
    N --> F[(NVR database)]
    S --> A[(Alert database)]
  end
  N -->|Optional MQTT events| R[Local read-only adapter]
  subgraph Commercial
    R --> I[Insights]
    U[Staff UI] --> P[Commercial API and authorization]
    P --> I
    P --> C[Customers]
    P --> T[Sales]
    P --> E[Team]
    T --> L[Loyalty]
    C --> L
    I --> D[(Commercial storage)]
    L --> D
    T --> D
    E --> D
    D --> W[Outbox worker]
  end
  X[Authorized POS input] --> T
  H[Optional customer portal] -->|Restricted API| P
```

Arrows show selected data paths. Every inbound path validates scope and input. Only the adapter needs access to raw events. The NVR never waits for the commercial service.

## Deployment comparison

| Approach | Cost and performance | Failure and privacy boundary | Operations and growth |
| --- | --- | --- | --- |
| Internal modules | Fewest processes and direct access | Shared startup, privileges, and resources | Coupled regression, rollback, and upstream merges |
| External only | Additional process and serialization | Independent sessions and storage | Easy local recovery, constrained by available signals |
| Hybrid, external first | Same initial cost as external | Narrow adapter trusted with raw events | Replaceable adapter, requires version fixtures and feature gates |
| Mandatory central service | WAN dependency and recurring costs | Centralized exposure and outage risk | Easier consolidation, harder offline operation |

## Accepted records

Each row records the context, alternatives, decision, risks, reversal, and trigger for review. The [audit](repository-audit.md) and [reuse matrix](reuse-matrix.md) identify baseline evidence.

| ADR | Problem and alternatives | Decision and consequences | Reversal and review |
| --- | --- | --- | --- |
| 001 Execution | FrigateApp starts communicators before camera processing. More internal dependencies couple startup. | Run an optional independent local service. Reserve CPU, RAM, I/O, and storage for recording. Shared hardware remains a risk. | Stop commerce and retain data. Move to another host if budgets fail. |
| 002 Integration | Selective, non-retained events limit coverage. Direct ZMQ or database reads couple to internals. | External read-only MQTT first. Report gaps. Use API reconciliation only with proven coverage. | Disable adapter. Consider a minimal extension only after measured accuracy failure, consumer inventory, regression and rollback plans, and approval. |
| 003 Modules | Network services complicate atomic sale and reward updates. | One modular application with bounded workers. Keep rules separate from UI, storage, and transport. Reports may contend with checkout. | Disable optional workers. Extract only with measured contention or independent scaling needs. |
| 004 Persistence | NVR cleanup and queued writes serve video. Mandatory PostgreSQL adds overhead. | Local SQLite per organization with dedicated migrations. Validate durability and writer contention. ORM selection remains open. | Restore compatible snapshot and reconcile newer writes. Evaluate PostgreSQL for lock waits, central operation, or availability requirements. |
| 005 Enrollment | Tracks cannot establish membership. Visible personal IDs expose customer data. | Voluntary opaque revocable QR and accessible fallback. Copies require additional checks for valuable actions. | Rotate credentials. Reassess fraud and checkout measurements. |
| 006 Points | Balance-only writes cannot explain refunds or changed rules. | Movements and compensations with versioned inputs and atomic balances. Reconciliation adds cost. | Freeze affected accounts and rebuild projections. Review layout if read or reconciliation budgets fail. |
| 007 Authority | Camera roles and browser providers carry NVR privileges and state. | Match the current UI with independent sessions and commercial permissions. Maintain a second session lifecycle. | Revoke sessions and remove optional links. Consider federation only with verified mappings and revocation. |
| 008 Offline | Independent branches can spend the same balance. Limits alone leave exposure. | Require program authority for shared redemptions. Pending accruals during outages reduce immediate availability. | Pause shared spending and reconcile. Consider preallocated reservations if outage costs justify complexity. |
| 009 Biometrics | Security recognition may emit names and retain samples. Shared galleries create purpose and licensing risks. | Default off. Prefer voluntary one-to-one verification with isolated templates and a complete QR path. | Disable capture and verify deletion through restores. Revisit after legal, model, accuracy, and resource checks. |
