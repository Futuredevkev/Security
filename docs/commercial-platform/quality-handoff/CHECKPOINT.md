# Active checkpoint

Desktop transfer, December 21, 2026. Branch `codex/product-quality`.
Last implementation `2fa566136d01e53d0540be9ac6c9c20a4040012b`.
The next commit contains transfer material only. No desktop test process
needs to be resumed. Docker was closed by the owner on the desktop.
Laptop Docker and tests are authorized for isolated synthetic work.
No real cameras, private data, model downloads, services, scheduled jobs,
deployment, external messages, further pushes or merges to stable.

## Immediate next work

1. Align the laptop with origin as described in [README](README.md).
   Review the full source mandate, rules and evidence. Record laptop
   resources, versions, time, branch, local edits and baseline hashes.
   Inspect `git diff 4215c8eb9..2fa566136 -- web`. The last four web
   commits have not been built or tested. Earlier green runs described in
   [product quality](../product-quality.md) predate them. The desktop
   offline npm install missed zwitch (ENOTCACHED). Use a clean locked
   install with the approved registry on the laptop. Keep lockfiles intact.
2. In web run npm ci, npm run i18n:extract in a disposable copy, inspect
   changes, npm run i18n:extract:ci, npm run lint, npm run build,
   node e2e/scripts/lint-specs.mjs and npm run e2e:build. Start with
   the command below, then run npm run e2e. Use the project's built
   preview and mocked sources. Never start a development server.
   Preserve failed output, diagnose failures and repeat after fixes.

~~~sh
npx playwright test --config e2e/playwright.config.ts --workers 2 e2e/specs/live.spec.ts e2e/specs/review.spec.ts e2e/specs/preview-rollover.spec.ts e2e/specs/export.spec.ts
~~~

3. Inspect Live WebP dimensions and timestamps, Review tabs and counts,
   keyboard selection and focus return at 320 px, touch, shortcuts, retry,
   timeout, denial, concurrent selection changes and server time zones.
   The generic mock acknowledges mutations without persisting them.
   Consider a per-test review store and server-day counts with explicit
   overrides. Confirm the real contract before changing behavior.
   In frigate/api/review.py a missing ID can yield success, and an
   existing HTTP test expects that behavior. A generic acknowledgement
   alone cannot prove every write persisted. Exercise missing and mixed
   IDs, racing updates and permission changes without weakening tests.
   Trace AnimatedEventCard, ReviewCard and Events independently.
4. Recapture original, received and candidate views with identical
   synthetic inputs, viewport, clock and theme. Inspect differences by
   eye. Keep old evidence. Run all profiles from the full mandate.
5. Continue the entire audit. Prioritize recording continuity and alarm
   delivery under sustained combined load, access revocation, economic
   integrity, retention, recovery, then usability, performance and design.
   Keep A02 live activation blocked pending peak evidence. A05 offline
   projection has no certified field input. The temporal grid cannot
   establish spatial coverage. Revisit all A through D and A01 through A10.
   Extend role exercises and both deterministic chat banks. Keep real
   inference, participant and site gates distinct from synthetic checks.
6. Repeat Python 3.11 commercial, sensor, integration and complete Frigate
   runs, OpenAPI, generated translations, static checks, both web packages,
   reversible upgrades and separate restores on the final candidate.
   Use product-quality.md, platform-integration.md, release-validation.md
   and package instructions. The prior Linux run needed executable tmpfs,
   a version module from the matching image and serialized workloads.
   Inspect capacity first. Do not clean Docker globally or build restricted
   images. Keep project-specific ports, volumes and data isolated.

## Exit criteria

Close every locally actionable item with evidence, including negative
and simultaneous cases. Maintain one working matrix. Resolve historical
duplicates explicitly. Do not convert missing evidence to a pass.
Deliver the owner's entire section 6, with separate lab, pilot and
production decisions. Last decision was synthetic lab only. No field
approval. Record blockers with responsible party, required evidence and
exact restart step while continuing all independent local work.

## Laptop intake, December 21, 2026, 14:22 UTC-3

The full current Spanish request is preserved locally in ../owner.txt relative
to the new repository root. Read it with the source mandate on resume. Only
one writer. Local commits only. No scheduled work or old camera permissions.

From the original Desktop/frigate checkout, git status, remote -v, branch -avv,
worktree list and fetch origin showed a clean adaptive-learning e78ce5547
13 ahead of its tracking branch. The other two clean worktrees remain at
afcf97583 and 4db84dceb. No product-quality checkout existed. The new
quality/frigate worktree tracks origin/codex/product-quality at
c944ddbaffa9ed7d50820b057bc3093e0f464ece, clean on entry.
git rev-list --left-right --count e78ce5547...c944ddbaf returned 0 and 30.
git rev-parse --is-shallow-repository returned false. rev-parse confirmed
origin/codex/release-validation at afcf975831b908f751139e9c645688f7bb093195,
16 commits behind intake, and the parent of stable b0c13d07b (security
automation) at aa063a28da370fd4ef6951ed36f22256fec2be2a.
check_continuation.py reported 12 representation differences and one
identical digest as expected. No current upstream comparison.

Windows build 26200 amd64, i7-6500U, four logical processors, Intel HD
520, 12460960 KiB usable RAM, 5491912 KiB free initially, 63.1 GB free
disk. Python 3.11.9 and Node 24.24.0. No Git author configured, use
per-command Codex <codex@localhost>. Docker 29.10.2 could not start
because WSL CreateVm timed out. Debian uname worked on retry.
Use ../py/Scripts/python and prepend the absolute parent directory to
PATH for npm.cmd and npx.cmd (isolated npm 11.6.2, verified registry
SHA512, corrected initial npm launcher path). Logs in that parent.
Keep the budgets in product-quality.md. Browser fixtures should add
zero production requests, writes, bundle bytes or recorder load.

Next inspect npm.log, build.log, sensor-deps.log, sensors.log and
commercial.log. Run the focused command above on an unused preview
port. Continue full source and matrix review. CSV parsing is not
individual evaluation. The desktop evidence remains historical.
