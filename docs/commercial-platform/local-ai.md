# Local read planning, stage 04

Disabled unless explicitly constructed. This Python 3.11 leaf has no
application imports, persistent state, jobs, global client or dependencies.
The main Dockerfile and the independent rehearsal archive each copy the
same local_ai.py. Ship the matching file with either source installation.
The commercial process needs no NVR, sensors, OpenCV or model to start.
No schema, endpoint, WebSocket, frontend or generated contract changed.

## Boundaries and handoff

Existing paths remain available during any failure.

    /chat -> admin check -> chat.py -> GenAIClientManager.chat_client
          -> existing approval and dispatch -> authorized evidence
    Staff Intelligence -> commercial API -> scoped reports -> official totals
    Classifier correction -> examples -> evaluation -> decision -> prior version

The last line describes the future candidate lifecycle. Stage 04 does
not start training, replace a classifier or alter recording. Keep learning
off during these checks. The learning stage must stop lower priority work
on any failing Health signal and verify a rollback independently.

Proposed integration for 05 and 06, up to and including Plan in this stage

    server session -> Scope + allowed read -> Planner -> admission
      -> one local selector -> strict label check -> fresh authority -> Plan
    Plan -> domain authorization -> typed read -> verify source and scope
      -> reauthorize delivery -> deterministic presentation and evidence

| Requirement | Authority and extension | Check | Recovery |
| --- | --- | --- | --- |
| Security | Existing admin /chat only, manager.local_selector() reuses the chat role lazily | TestSelector rejects other roles, hosts and providers | Return to existing event list |
| Staff | Authenticated staff service supplies its own Llama and sales read permission | Contract.test_identity, two organizations by two sites, repeated actor and conversation | Use authorized sales report |
| Privacy | Separate server scopes, callbacks and audit stores. No history in the transport | test_wire, test_identity, test_concurrency | Cancel tasks and discard scopes on logout or restore |
| Provider | Fixed loopback completion, constrained text only | test_probe, test_wire, test_limits | Disable after failure, explicitly probe again |
| Resources | Per-domain admission and a shared local file lock | test_concurrency, test_disconnect, ai_load and recording probe | Cancel, investigate pressure and repeat baseline |
| Installation | Standard library leaf copied by each packager | test_imports and isolated rehearsal | Restore matching code bundle, leave business journals intact |

Use version 1 only. Construct Scope exclusively from the authenticated
server context. Use opaque references, never bearer secrets. Bind one
Planner per application to the domain, selector, protected absolute lock
directory, live permission check, health snapshot and domain audit sink.
Callbacks must be fast, nonblocking and local. Keep session, organization,
site, actor, conversation and grant revision matched on every check.
Invalidate the snapshot on changes and reject unknown or stale health.
Use separate OS identities, distinct provider keys and distinct audit
destinations. Record only an opaque correlation ID, time and outcome.
Never serialize Scope, questions, provider responses or keys in logs.

Await probe(scope) after installation and each trusted model change.
Require the expected read and an abstention. A successful probe only
attests to constrained text selection. Vision, native tools and embeddings
are deliberately unavailable. Refuse requests needing those features.
Await propose(scope, sanitized_question) for each short request. Do not
include secrets, media, retrieved data or transcripts. No session or prior
turn travels with it. Treat even a valid selection as untrusted. Cancel
the task on disconnect. Map Failure codes to domain translations and
offer the existing report or event viewer. No automatic retry.

05 owns security_events and 06 owns staff_sales. clarify requests more
information. No model-supplied arguments, amounts, links or commands.
Each domain must resolve periods, row bounds and evidence through its own
authorized handlers. Recheck permissions at execution, delivery, history
restore and evidence open. Include effective scope, period, cutoff, source
revision, coverage, structured verified rows, source IDs, warnings,
clarifications and status in that domain's response. No direct database
access across domains. Keep drafts, expiring history and retry semantics
inside those applications. Never pass staff output to order or incentive
commands. Reuse the previous stage's authenticated projections only.

Add a question by extending Plan and the domain allowlist, grammar and
negative fixtures together. Add a provider by implementing Selector with
the same cancellation, no-egress and output limits and running Contract.
Keep sensor additions in sensors/contract.py and routing.py, and classifier
types in the existing classification configuration and input parity tests.
Neither should require changes to inference transport.

## Offline operation

* Owner. Keep this option off until licensing, isolation, model quality and
  recording checks pass. The only tested language combination here is
  Python 3.11 plus a synthetic provider and an HTTP protocol double.
  No language runtime or weights shipped. No additional license accepted.
* Installer. Use a trusted, isolated, single-host environment with no
  outbound access. Provision one local directory with three one-byte files
  named security, staff and inference. Grant both processes read/write on
  inference and each its own file, with no directory replacement rights.
  Use one kernel and local filesystem with working advisory locks. Do not
  mix Windows and WSL locks or assume loopback crosses containers.
  Never expose the provider on the LAN. Do not enable shared operation
  across namespaces without a tested private boundary.
* Administrator. Before importing an offline llama.cpp build and a small
  quantized GGUF, verify supplier signatures, digests, commercial rights
  for both, version, disk and memory headroom. Record those separately.
  Test CPU first, one slot, 2048 context, no prompt logging, remote tools,
  downloads, prompt reuse or telemetry. Require disconnect cancellation
  and independent resource limits. Use the server's local model file mode,
  alias lab and a protected key file. Example for a compatible build

      llama-server -m approved.gguf --alias lab --host 127.0.0.1 --port 8080 -c 2048 -np 1 -ngl 0 --api-key-file keys.txt --log-disable

  Require HTTP/1.1 fixed length /completion responses with matching model,
  stop true, truncated false and content. Use separate random URL-safe
  alphanumeric keys with underscores or hyphens, 24 to 128 characters.
  For security require the configured llamacpp chat role, that exact base
  URL (optional /v1), alias and secret. For staff use Llama("lab", key).
  Rebuild bindings on configuration changes. Never use the generic role
  as fallback. The existing generic chat is outside this admission path.
  Dedicate the server to controlled requests during tests.
* Operator. A second request in the same domain returns busy. At most
  one other domain can wait. Input is at most 768 UTF-8 bytes, prompt
  1400 bytes, output 16 tokens and body 8192 bytes. Check the actual
  tokenizer before approval. Default deadline eight seconds, maximum ten.
  Recheck health and access every 100 ms during inference and every 25 ms
  while queued. Stop on coverage loss, recording degradation, memory,
  storage, backlog or reliable thermal alarms. Recording, alarms and
  detection take precedence. Closing the socket releases client resources.
  Confirm server-side release separately before production.
* Recovery. Stop admission, cancel active tasks and verify provider idle.
  Restore trusted binaries, model and keys offline, reset sessions, repeat
  probe and recording checks. No new application backup or migration.
  To withdraw, disable the caller, remove its dedicated keys and retire
  only unused lock files after all clients exit. Keep official records and
  follow the existing reconciliation procedure after a business restore.

## Reproduction and local evidence

The parent is 7bd058a4298760685a3c656e5d61c1af58a3d359. The code
revision is 4f257a529135b7079ba82a892169c1e11de9a660. Windows, Ryzen
5 7600X, 15893668 KiB visible RAM with 2549380 KiB free at inventory,
RTX 4060 with 4502 of 8188 MiB free, driver 616.56, about 11.44 GB
free on the work volume. Neither llama-server nor Ollama on PATH,
no default Ollama model directory or approved weight manifest supplied.
No search through private files. This is an observed footprint, not a
minimum for a language model. No GPU language or NVDEC experiment.

Use Python 3.11.18 and the existing commercial/requirements-test.txt.
Run from the root. Use the same pinned synthetic lab as
[the desktop reference](desktop-rtx4060.md), project ai04lab on an unused
port, base Compose file only, openvino profile, no pull. Measure time to
healthy, warm up 60 seconds, then repeat the 30 second measure.py probe
with --check-fps 5 five times on the same running loop. Run each of the
following clients concurrently with its corresponding middle probe,
starting just before sampling and waiting for both to finish. Record
free GPU memory with nvidia-smi before each probe. Always run Compose
down -v for this disposable project in finally.

    python -m commercial.tests.ai_load security
    python -m commercial.tests.ai_load staff
    python -m commercial.tests.ai_load both

Fixed targets before sampling were zero skips, drops and frame discrepancies,
absolute adjacent gap at most 1 ms, simulator p95 below 250 ms and p99
below 1000 ms. Each load lasted 45 seconds, 35 ms synthetic wait per
selection plus 40 ms client think time. First call and inclusive warm
quantiles in milliseconds. No token stream, so first token timing is
unavailable. NVR health took 76.03 seconds including container creation.
The provider simulation starts in process and has no weight loading phase.

| Clients | Calls | First | Warm p50 / p95 / p99 | Client CPU seconds |
| --- | ---: | ---: | --- | ---: |
| Security | 480 | 63 | 47 / 47 / 63 | 0.453 |
| Staff | 482 | 46 | 47 / 47 / 63 | 0.438 |
| Both, security | 357 | 31 | 94 / 109.25 / 125 | 0.422 combined |
| Both, staff | 357 | 93 | 94 / 109 / 125 | included above |

Seven cached samples per window. Real OpenVINO CPU detection and software
decoding with two readers of the same synthetic 10 fps source, 2 cores
and 3 GiB NVR allowance. Cumulative finalized frames and bytes per reader,
including startup. Peak NVR cgroup bytes include tmpfs. GPU free MiB is
a host snapshot. Other workloads including regression tests overlapped.

| Window | NVR cores | Peak bytes | GPU free | Detection ms | Frames | Recording bytes |
| --- | ---: | ---: | ---: | --- | --- | --- |
| Off | 0.479 | 1018568704 | 4422 | 4.31 to 5.53 | 1000 | 2930628 |
| Security | 0.526 | 1082613760 | 4430 | 5.53 to 7.42 | 1300 | 3810749 |
| Staff | 0.459 | 991277056 | 4359 | 5.16 to 6.32 | 1800 | 5280726 |
| Both | 0.402 | 904601600 | 5145 | 4.51 to 24.49 | 2200 | 6451112 |
| Recovery | 0.420 | 920813568 | 5152 | 4.70 to 4.94 | 2800 / 2900 | 8211354 / 8506191 |

Capture 5.0 to 5.1 and processing 4.9 to 5.1 fps. All five probes
passed with zero skips, drops, discrepancies and adjacent gaps. The
recovery probe counted one more finalized segment on B in sequential
queries. No claim of synchronized endpoints. Peak active selections one.
One queued domain was exercised and a second same-domain request rejected.
The concurrent detection spike warrants a new comparison with approved
weights. This does not establish sustained deployment capacity, device
scaling, field reliability or language accuracy.

## Regression checks

* Windows discovery with python -m unittest discover -s commercial/tests
  passed 149 tests in 105.35 seconds. The final standalone run of
  python -m unittest commercial.tests.test_local_ai passed seven including
  the subsequent disconnect test. An initial architecture assertion compared
  a submodule against top-level standard library names. Fixed the check
  and replaced dynamic fixture arguments flagged by strict typing.
* Ruff 0.17.8 check and format --check on commercial, local_ai.py and
  the changed Frigate files passed. Python -m mypy --strict
  --follow-imports=silent commercial local_ai.py passed with mypy 2.5.0.
* Node 24.16.0, npm 11.13.0, npm ci from cache. In commercial/web run
  npm run build, lint, i18n:check and npm run e2e -- --workers=1
  --grep "orders:|independent customer". Both bundles and six cases passed.
  In web run npm run e2e:build and npm run i18n:extract:ci. Both passed.
  npm run lint reported no ESLint errors, 153659 warnings and the inherited
  e2e:lint failure of 20 errors across 49 specs. No web diff from parent.
  Playwright lacked headless shell 1255. Retried chat.spec.ts with a
  temporary config extending the existing config and setting launchOptions
  executablePath to cached shell 1259. One worker, 23 passed, desktop
  skipped the mobile-only case. These use existing surfaces and fixtures.
* Run python -m commercial.deployment.package . ai04.zip and python -m
  zipfile -t ai04.zip. Extract to an empty directory, copy only
  commercial/deployment/rehearse.py to its root and run python -m rehearse.
  Verified local_ai import with no frigate package, 1028096 byte synthetic
  store, backup 47 ms and restore 31 ms.

### Optional real provider qualification

Only after the offline checks above, with no other workloads in the
qualification environment and the three lock files in a fresh lab-locks
directory, run this from an interactive Python terminal. The constant
health snapshot is exclusively for this isolated fixture. Repeat for
Domain.SECURITY using its own key. Reject the build on either failure.

~~~python
import asyncio
from getpass import getpass
from pathlib import Path

from local_ai import Domain, Health, Llama, Planner, Scope

scope = Scope(Domain.STAFF, "test", "site", "user", "session", "probe", "1")
planner = Planner(
    scope.domain,
    Llama("lab", getpass()),
    Path("lab-locks").resolve(strict=True),
    lambda current, read: current == scope,
    lambda: Health(True, True, True, True, True),
    lambda current, outcome: print(outcome),
)
print(asyncio.run(planner.probe(scope)))
~~~

Follow with the domain question suites in 05 and 06 and the combined
acceptance in 08 and 09. Measure actual token latency, memory, concurrent
loads and cancellation at the server. Never infer approval from this
two-question smoke test.

### Isolated Linux regression

Use the existing security-local-frigate image with no network, health
check or pull, a shell entrypoint, disposable tmpfs at /check and /tmp
and /check as the working directory. Extract git archive of frigate,
sensors, migrations, local_ai.py and commercial/tests/test_local_ai.py.
Create frigate/version.py per Makefile (0.19.0 with short parent suffix).
Preload Keras applications before the existing classification mock.

    python3 -u -c 'import tensorflow.keras.applications,unittest;unittest.main(module=None)' frigate.test.test_chat_tool_approval frigate.test.test_classification_input_parity frigate.test.test_security_alerts frigate.test.test_sensor_console sensors.test_lab sensors.test_bridge frigate.test.test_genai_providers frigate.test.test_local_selector commercial.tests.test_local_ai

First run during concurrent load had one error in 176 tests. The sensor
crash-in-write child exceeded its 30 second timeout. Repeated the entire
selection including the new disconnect case after load ended. All 177
passed in 9.35 seconds with the original timeout. The cause of the slow
child was not isolated. These are targeted regressions, not a full NVR
suite or an image build. The measured recording lab used its existing
pinned image. The changes ran separately from source. The disposable
Compose project, networks and test containers were removed.
