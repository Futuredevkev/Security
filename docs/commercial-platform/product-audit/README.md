# Product audit record

Durable state of the audit. Resume from this file, not from chat history.
Owner-facing proposals, in Spanish: [propuestas.md](propuestas.md).
Last updated December 25, 2026.

## Resume procedure

1. Read this file, then `git status --short --branch` and `git log --oneline -5`.
2. Compare the branch table with `git branch -vv`. Git wins over this file.
3. Continue from [Next tasks](#next-tasks). Do not repeat areas marked read
   unless their files changed since the recorded commit.
4. Mark work complete only with a command result or a file reference.
5. Update this file before ending a session, after each branch and before
   context runs low.

This record lives on `docs/product-audit`. From another branch, read it with
`git show docs/product-audit:docs/commercial-platform/product-audit/README.md`.
Do not push this branch without the owner's approval. The remote is public and
this record lists unresolved weaknesses.

## Purpose and objectives

A locally operated product for small stores, starting in Salto, Uruguay. It is
installed company by company and has two independent halves.

| Half | Problem | Success |
| --- | --- | --- |
| Security (Frigate fork plus `frigate/security_alerts`, `sensors`) | Video is recorded but nobody reacts in time | An authorized person takes each incident, with a traceable outcome |
| Commerce (`commercial`) | The owner lacks a private view of sales, visits, loyalty and staff incentives | Complete, understandable and recoverable journeys around a real sale |

Principles stated by the owner: no mandatory cloud, each half works without the
other and without AI, separate permissions and data, people decide, and every
improvement is reversible. Success is measured by complete journeys, not by the
number of modules.

Intended maturity: a professional, installable product. Demonstrated maturity:
broad automated coverage on synthetic data. No field trial, real provider
delivery, real POS or physical sensor has been demonstrated.

Documented exclusions: replacement POS, tax invoicing, ERP, payroll, SaaS,
payments, biometric tracking, calls to emergency services, and autonomous
physical or employment decisions.

Sources: `continuation-pack/mandato-original.txt`, [roadmap](../roadmap.md),
[architecture](../architecture.md), [privacy](../privacy.md),
[pilot rehearsal](../phase-13.md), and two owner briefs kept outside this
repository (`PROMPT_ANTIGRAVITY_*.md` in the parent folder).

## Repository and history

| Point | Commit | Meaning |
| --- | --- | --- |
| Upstream base | `aa063a28d` | Frigate dev, 644 commits past v0.18.4 |
| Stable alerts | `b0c13d07b` | First security automation |
| Audited base | `d6ad3c915` | Includes AUDIT-01 to AUDIT-11 |

Main branch: `feat/security-automation-suite`. At audit time every local branch
was contained in the working branch. Only Dependabot remotes were unmerged.

## Architecture found

- Frigate dispatcher -> `SecurityService` -> private SQLite (incidents, jobs,
  append-only journal) -> channel workers.
- `commercial` staff app (8765) and customer portal (8766) are separate
  processes over one SQLite file, schema 21. They never import `frigate`.
- MQTT is the only path from cameras to commercial Insights.
- `local_ai.py` is the only shared module.

## Coverage

Depth: **R** relevant code read, **S** searched or sampled, **D** documentation
only, **T** existing tests executed. T does not imply that code was reviewed.

| Area | Depth | Notes |
| --- | --- | --- |
| `frigate/security_alerts/{config,store,service,policy,channels}.py` | R, T | 33 tests |
| `frigate/api/security_alerts.py` | R, T | Every route requires a named administrator |
| `frigate/security_alerts/{coverage,learning,habits,review_policy}.py` | S, T | Learning accepts dry-run cases only |
| `frigate/comms/webpush.py`, `frigate/notices` | S, T | Push topics confirmed |
| `sensors/` | S, D, T | Bridge input confirmed |
| `commercial/reward_*`, `contact_preferences.py` | S, T | Main audit covered delivery paths |
| `commercial/{sales,orders,campaigns,incentives,team,loyalty}.py` | S, T | Not reviewed line by line |
| `commercial/insights/` | S, D, T | Forecast mathematics not reviewed |
| `commercial/web/src`, `web/src` additions | S, T | Browser runs on the audited base |
| Upstream Frigate outside the fork | T | Not audited |
| Live providers, hardware, Linux service install | None | Not verifiable here |

## Confirmed findings

IDs match [propuestas.md](propuestas.md), which holds impact, dependencies,
effort and consequences. Technical findings keep their original IDs.

| ID | Class | Evidence |
| --- | --- | --- |
| F01 | Critical | `web/src` calls only `security-alerts/learning`. The chat can list incidents when asked. No screen acknowledges them or changes the mode. The Sensors page serves the lab only. |
| F02 | Critical | `store.py:notify` sets `notified` before sending (A5). Partial fix on its own branch. |
| F03 | Critical | `unexpected_restart` is created only after the host returns. No outbound heartbeat found. |
| F04 | Important | `api/security_alerts.py:operator` requires admin. One email recipient. Voice contacts are global. |
| F05 | Important | No settings screen references `security_alerts`. |
| F06 | Important | `webpush.py:publish` handles reviews, triggers, camera monitoring and tests, not incidents. |
| F07 | Important | No retention hold or export link in `frigate/security_alerts`. Media follows normal recording retention. |
| F08 | Important | `sabotage` is rejected by `config.py:validate_rule`. `ImageCheck` is used only by the learning API. |
| F09 | Important | Campaign, team and import text says synthetic only. No per-feature readiness state exists. |
| F10 | Important | `import_inputs.py` accepts csv, xlsx, ocr and simulated `pos-v1`. |
| F11 | Important | Commercial backup is a manual command. Alert storage has documentation only. |
| F12 | Important | Private JSON written by hand. One systemd unit, none for the portal (M11). |
| F13 | Important | A3, A4, M1 to M4. Provider callbacks have no production caller. |
| F14 | Recommended | `commercial/web/portal/index.html` has no web app manifest. |
| F15 | Recommended | `api/learning.py` rejects cases that are not dry run. |
| F16 | Recommended | `sensors/bridge.py` receives camera motion only. No network intake found. |
| F17 | Recommended | No scheduled owner summary found. |
| F18 | Recommended | `local-ai.md` records no approved runtime or weights. |
| F19 to F21 | Optional | Suggestions without a documented requirement. |

This table describes the audited base. The branches under Progress resolve every
finding except F10, F16 and F18, which wait for something external, and F19 to
F21, which were not requested. For F13, customers still get no Telegram notices.

## Decisions and criteria

- Labels separate documented requirements, justified needs and suggestions.
- Critical is reserved for breaking the chain detect, notify, attend, resolve.
- Two outboxes stay separate. Only provider transport is shared.
- Commerce must not inherit camera access. Any link to video opens under the
  recorder's own session.
- Real channels stay off until an authorized pilot.
- No merges, force pushes, resets, cleans or branch deletion.

## Progress

| Branch | State |
| --- | --- |
| `test/commercial-ci` | Complete, pushed. Remote CI result not checked. |
| `fix/login-rate-limit` | Complete, pushed at `99c706346`. 388 tests, mypy and Ruff passed. Browser tests not run on this change. |
| `fix/security-alert-delivery` | Complete, pushed at `96547ac58`. Full recorder suite passed, 2,772 tests. Resolves F02, A5 and M10. |
| `feature/security-incident-inbox` | Complete, pushed. Resolves F01. |
| `feature/incident-evidence` | Complete, pushed. Resolves F07. |
| `refactor/notification-transport` | Complete, pushed. Resolves M9. |
| `feature/installation-heartbeat` | Complete, pushed. Resolves F03. |
| `feature/notification-callbacks` | Complete, pushed. Resolves A3, M1 and M2. |
| `feature/unified-notifications` | Complete, pushed at `19124cabc`. Resolves A4, M3 and M4. 377 commercial tests, mypy and Ruff passed. Orders and rewards browser tests passed in three sizes. |
| `feature/security-responders` | Complete, pushed at `f80cc69b2`. Resolves F04. 86 alert, chat and console tests passed. |
| `feature/security-incident-channels` | Complete, pushed at `ec13ca60b`. Resolves F06. Alert, web push and configuration tests passed. No real provider or device used. |
| `feature/security-rule-editor` | Complete, pushed at `5abd6d08d`. Resolves F05. Settings, navigation and command menu browser tests passed. |
| `feature/commercial-navigation` | Complete, pushed at `9c3f66936`. Resolves M5 to M8, F09 and F14. |
| `chore/operations-docs` | Complete, pushed at `4496362ab`. Resolves M11, F11 and F12. Installation rehearsed with systemd on Debian 12 and on GitHub's Ubuntu runner. |
| `feature/camera-tamper` | Complete, pushed at `2d7701621`. Resolves F08. Measured on simulated changes only. |
| `feature/alarm-feedback` | Complete, pushed at `6684a4c49`. Resolves F15. Also fixes browser tests that failed on Linux. First green remote CI run. |
| `feature/owner-summary` | Complete, pushed at `6955edfb0`. Resolves F17. Remote CI green. 397 commercial tests, 99 commercial and 870 recorder browser tests passed (160 skipped). The recorder suite ran 2,945 tests with 38 import errors, all commercial modules whose packages that image lacks. |
| `docs/product-audit` | This record, local only. |

The owner approved the updated plan in full on December 25, 2026, with an
owner-operated receiver outside the store as the default for F03.

## Still to investigate

- iPhone behavior of the customer portal, on a physical device.
- Which POS and export formats candidate stores use.
- Uruguayan retention and registration duties, with local counsel. A web search
  returned no Uruguayan source.

## Known limits

- Remote CI failed from `test/commercial-ci` to `feature/camera-tamper` on the
  commercial browser tests. The causes were a missing test dependency and races
  in the tests, both fixed in later branches, not in those.
- `test_staff_chat.StaffChat.test_privacy` failed once on a slow Linux
  container. The cause is unknown.
- The callback service was never seen answering with a valid configuration, and
  `--video-compose` of the installer was not run.
- No real provider, USB disk, iPhone, sensor, POS or camera over several days.

## Next tasks

1. The owner decides when to merge, starting from `test/commercial-ci`, or only
   `feature/owner-summary`, which contains every other branch.
2. Pilot with real channels, cameras and devices.
