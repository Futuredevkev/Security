# Local validation and release gates

Parent a22b9d1e389dbb96b6ab6039c60ab0081cc82193. Implementation
89eb5c3fe and exercises ee38f25de on codex/security-sensor-integration.
The original desktop branch, stable b0c13d07b and commercial worktrees
remain separate. All fixtures are fictional. No service was installed.

## Reproduction

Use the commands in [the runbook](README.md) and these additional
checks from the repository root. Windows used Python 3.11.18 with
Pydantic 2.14.4, ruamel.yaml 0.19.1, tzdata 2026.6 and psutil 7.2.2.
An isolated Python 3.11 environment can install the lab dependencies
with the first command. The existing regression suites need their own
repository dependencies.

```sh
python -m pip install pydantic==2.14.4 ruamel.yaml==0.19.1 tzdata==2026.6 psutil==7.2.2
python -m ruff format --check sensors
python -m ruff check sensors
python -m mypy --strict --follow-imports=silent sensors
python -m unittest discover -s frigate/test -p test_security_alerts.py
python -m unittest discover -s commercial/tests
git diff --check a22b9d1e3 HEAD
```

| Check | Windows | Linux |
| --- | --- | --- |
| sensors.test_lab | 18 passed | 18 passed |
| Existing security alerts file | 33 passed | 33 passed |
| Existing commercial suite | 117 passed | 117 passed |
| Ruff format, lint and strict mypy | Passed on new package | Not repeated |

Linux used temporary network-disabled containers with the repository
mounted read-only. The cached ghcr.io/blakeblackshear/frigate:aa063a2
image ran python3 -B from the mounted checkout instead of starting the
NVR. The initial 17 sensor tests passed on the container filesystem
in 150.114 s. The final 18 passed with a private 128 MiB tmpfs in
0.501 s. These timings have different storage and test counts.
Commercial tests used python:3.11-slim with a temporary Linux dependency
target from commercial/requirements-test.txt, two CPUs and 1 GiB.
They finished in 294.919 s. No development server, hardware, public
listener, image build or production data was used.

The first Windows module invocation failed while importing the full
Frigate test package without requests. Importing the store also needed
ruamel.yaml. Temporary dependencies and direct discovery isolated the
alert file. One of 33 then failed because peewee was absent. Adding
peewee 3.19.0 to the temporary target fixed it. The first strict type
checks found a reused job variable and an untyped timestamp list.
Both were corrected and rechecked. This is scoped regression evidence.
The complete NVR suite, frontend, translations, OpenAPI regeneration
and browser checks were outside the changed files.

## Traceability

Test names below omit the test_ prefix. Each uses fresh storage.
To reverse any exercise discard its temporary installation. For a
retained independent lab follow the restore and rollback procedure
in the runbook.

| Requirement | Component and passing test | Remaining risk |
| --- | --- | --- |
| Catalog, units, extensibility | contract.py, simulator.py, profiles_and_counter_adapter, validation | 38 categorical and seven metric contracts. No manuals or device evidence. |
| Camera alone, two views and shared door evidence | routing.py, video_only_two_views_and_two_doors, sensor_first_and_zone | Co-occurrence cannot establish causation. No real media. |
| Scope, expiry, grants and exports | lab.py, scope_rotation_and_export, validation | Trusted Python host. No live TLS broker or browser sessions. |
| Time, revisions, reset, retained replay, silence | schedule_revision_rollback, zone_override_and_anchored_window, order_replay_disconnect_and_clock | Requires honest epoch, event IDs and source quality. |
| Emergency, maintenance and retirement | maintenance_critical_and_retirement, supervision_and_low_battery | Independent response remains necessary. |
| Handoff, retries, expiry and uncertainty | delivery_and_operator, expiry, interrupted_preview | Only a simulated preview. No proof of receipt by a human. |
| Loss, quotas and overload | bounded_overload_and_disk_full, delivery_saturation | Broker slot 33 and report 65 in one second rejected. 257 distinct alarms preserved, 256 pending previews and one recorded capacity loss before escalation. Configured bounds do not measure maximum throughput. |
| Failure during commit, recovery and replay | crash_in_write, restart_after_detection, old_backup_and_uncertain_work | Abrupt child exit with an open transaction preserved committed power loss. SQLite page exhaustion returned SQLITE_FULL with integrity intact. Older snapshot retained one of two events and no executable old jobs. Physical power loss and off-host recovery remain untested. |

## Paired measurement

Predeclared at 10 reports/s, p95 below 50 ms, p99 below 100 ms, sampled
process RSS below 128 MiB, average process CPU below 0.25 cores, all
frames present with continuous timestamps. The same host and unchanged
host quotas ran fresh Python processes sequentially. Each generated
640x360 software video at 10 fps for 300 frames with one encoder thread,
six five-second segments and no people. FFprobe decoded every frame.
The enabled process injected 300 signals, ten opening reports and 290
closed reports, and advanced preview work once per signal. Off measures
the empty loop with imports. CPU, RSS and write counters cover Python,
excluding the video subprocess and OS cache. They do not measure NVR
resource cost. Other desktop activity was uncontrolled.

| Final repeat | Off | On |
| --- | ---: | ---: |
| Wall seconds | 29.900 | 29.905 |
| Average cores | 0.00261 | 0.00313 |
| Sampled RSS start / peak / end, MiB | 35.09 / 35.10 / 35.10 | 36.94 / 37.43 / 37.43 |
| Process write bytes | 0 | 16,456,408 |
| Loop p50 / p95 / p99, ms | 0.0022 / 0.0031 / 0.0080 | 1.1361 / 2.0995 / 4.4723 |
| Maximum sampled overdue queue seconds | N/A | 0 |
| Frames per segment | 50 each | 50 each |
| Decoded frames / wall second | 10.033 | 10.032 |
| Adjacent presentation intervals outside 100 ± 1 ms | 0 | 0 |

First enabled pass before indexing and refactoring measured 1.1073 /
1.6707 / 3.9810 ms, 37.46 MiB peak, 0.01045 cores and 15,059,896
write bytes. Both pairs passed the stated short-run thresholds.
The 299 presentation intervals include all five segment boundaries.
Neither run measured sustained memory, disk endurance, model inference,
Frigate skip counters or simultaneous camera capacity.

The [earlier desktop trial](../docs/commercial-platform/desktop-rtx4060.md)
found database gaps up to 5.172 s, then 4 s, then 1.748 s with split
inputs despite complete per-segment frame counts. That distinguishes
segment timing from internal frame counts. This test checks continuous
presentation timestamps, with no NVR database or GPU. It cannot explain
or clear the prior failures. Keep the software default. An authorized
retest needs synchronized independent streams with source frame IDs,
segment timestamps and hashes, database boundaries, host I/O waits,
decoder and detector counters, matched CPU/GPU runs and full-shift
recording on the intended storage.

## Scripted quality comparison

quality.py fixes six positive reference slots out of twelve before
presenting separate contact and video event lists over one simulated
hour. One five-minute slot is deliberately unavailable. The denominator
includes its missed event. Fusion opens on either signal and groups
coincident reports. These are scenario outcomes, not detector metrics.

| Input | Precision | Sensitivity | False reports per simulated hour | Misses | Missing seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| Video | 80% | 66.7% | 1 | 2 | 300 |
| Contact | 80% | 66.7% | 1 | 2 | 300 |
| Combined | 71.4% | 83.3% | 2 | 1 | 300 |

No real-world accuracy claim follows. The combined rule preserved one
additional event and admitted another nuisance report. Validate any
threshold against independent labels, lighting, pets, occlusion,
network loss and shifts before considering a pilot.

## Release decision

Keep this as an offline lab. Live interfaces, protected broker sessions,
physical controls, channel recipients, a bilingual accessible Frigate
operator UI, production migrations, ongoing monitoring, hardware and
field trials require separate scope and acceptance. No physical, legal,
security certification or commercial readiness is asserted.
