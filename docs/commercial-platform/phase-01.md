# Phase 1 validation record

The owner approved local integration of phase 0 and implementation of phase 1. The integration branch advanced by fast-forward to 2be6774f6. The owner subsequently authorized local phase 1 integration. The integration branch advanced by fast-forward to 4d8d598f2. Commit 60dc34e91 pins commercial web checkouts to LF after a Windows checkout caused 21 Prettier warnings. The application files were unchanged. All 30 commercial tests, 33 security alert tests, eight browser scenarios, lint, type, formatting, locale and production build checks passed on integration. No NVR file, API, config, migration, or generated specification changed.

## Reproduction

From the repository root, with a dedicated Python 3.11 environment activated and Chromium available for the pinned Playwright version, run the following checks. The [runbook](foundation.md) covers private configuration. Tests use temporary SQLite files and simulated inputs. Do not run synthetic load on a recording host.

```powershell
python -m pip install -r commercial/requirements-test.txt
python -m unittest discover -s commercial/tests
ruff check commercial
ruff format --check commercial
mypy --strict commercial
python -m commercial.benchmark
$env:COMMERCIAL_PYTHON = (Get-Command python).Source
Set-Location commercial/web
npm.cmd ci
npm.cmd run lint
npm.cmd run i18n:check
npm.cmd run build
npx.cmd playwright install chromium
npm.cmd run e2e
```

## Evidence and open acceptance gates

| Area | Result |
| --- | --- |
| Storage | 14 unittest cases passed. Includes rollback during interrupted DDL and abrupt process exit, write contention, scope constraints, WAL snapshots and restored session and intake revocation. |
| Staff API | 9 unittest cases passed. Includes simultaneous duplicate commands, stale versions, role denial, two organizations with overlapping local names, scoped audit, pagination, cookie revocation, owner reset, disk failures and observer authorization. |
| MQTT | 7 unittest cases passed, including real Paho against a local protocol fixture. Two separate Moquette 0.18.2 loopback trials with synthetic scoped accounts exercised QoS 1 delivery, restart, reconnect, and replay. Each ended online with one projection, one duplicate, one outage, and no rejected or dropped messages. Broker TLS and actual camera feeds remain untested. |
| Backend quality | Dependency compatibility check, Ruff lint and formatting, and strict mypy passed. The expected storage error log in the injected failure test is sanitized. |
| UI | Clean npm install, ESLint, Prettier, bilingual key checks, TypeScript and Vite production build passed. Eight Chromium scenarios passed across desktop and emulated mobile. The production bundle uses a real ASGI test bridge. Some network failures and configured observer states are simulated. |
| Design | Compared Frigate users settings from its baseline web build and official fixtures against staff administration at 1366 by 768 and 375 by 812 in light and dark modes. The commercial UI shares theme CSS, fonts, buttons, inputs and tables. Mobile forms use full width with stacked actions. Staff rows include assignment details. Keyboard flows and high contrast were exercised. No screen-reader or physical device certification. |
| HTTPS | A temporary loopback Uvicorn instance with a locally trusted test certificate served compiled assets. Verified the root document, CSP, setup, secure session, profile and logout. Stopped after the test. No external deployment. |
| NVR regression | In a separate Python 3.11 environment, 33 security alert tests passed with unittest discovery targeting test_security_alerts.py. WebSocket and recording cleanup imports were blocked on Windows by the Unix resource module. The full NVR suite, Linux service unit, shared-host CPU and memory limits, and physical camera recording continuity under overload require a compatible host. |
| Operations | The command-line tools use distinct paths for backup and restore. No real data was touched. Production backup objectives, retention policy, storage quotas and restore rehearsal on target equipment still require site approval. |

## Synthetic measurements

Windows, AMD Ryzen 5 7600X, Python 3.11.18, SQLite 3.55.0. One local ASGI process using TestClient, no network, TLS, cameras, or NVR load. Five warm-up calls per operation then 100 measured calls per data point. First page of 50 audit rows with one reader, or business creation with four concurrent clients sharing an owner session. All requests succeeded. Each group starts with approximately the listed audit history. These single-run observations do not establish production capacity.

| Initial audit rows | Operation | Requests/s | p50 ms | p95 ms | p99 ms |
| --- | --- | ---: | ---: | ---: | ---: |
| 1,000 | Read | 229.6 | 3.92 | 6.54 | 7.51 |
| 1,000 | Create | 203.5 | 18.08 | 27.89 | 30.52 |
| 10,000 | Read | 187.3 | 4.93 | 7.52 | 9.99 |
| 10,000 | Create | 211.1 | 16.59 | 30.52 | 34.39 |
| 100,000 | Read | 209.8 | 3.83 | 8.21 | 15.62 |
| 100,000 | Create | 176.1 | 19.33 | 37.21 | 66.83 |

At 100,000 rows the initial write p95 was 120.53 ms at 121.3 requests/s. Serializing before opening connections reduced throughput to 89.5 requests/s. Acquiring a bounded writer lock after opening the connection produced the table above. SQLite still arbitrates other processes. The experiment used the original HTTP test client before switching to httpx2 for the final suite. Repeat with representative disk, sustained workloads, and competing NVR traffic before setting service limits.

## Independent review and decision

Review found a possible gap between disabling a source and reloading the committed grant, missing owner recovery, global audit sequence visibility, and mobile layout differences. The implementation now stops intake on a failed grant read, permits disablement below the reserve, provides console recovery, scopes audit cursors per organization and branch, and matches the mobile form pattern.

Integrated locally only. The recovery tag is commercial/phase-01-integrated. Production acceptance remains open until NVR availability, load, Linux regressions, broker TLS, and the site-specific [privacy gates](privacy.md) are verified. No approval for phase 2 is implied.
