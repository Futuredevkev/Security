# Security laptop handoff

## Start here

The last desktop implementation commit is
`2fa566136d01e53d0540be9ac6c9c20a4040012b`. The transfer commit adds this
directory. Resolve that commit with `git log -1 --diff-filter=A --format=%H -- docs/commercial-platform/quality-handoff/README.md`.
Fetch origin and retain the latest descendant on `codex/product-quality`.
Never reset a laptop checkout to the desktop hash. Inspect all worktrees,
uncommitted files and unique commits on both sides first. Fast-forward
only when safe. Preserve both histories on divergence. Keep the original,
stable and desktop audit worktrees untouched.

Read these in full before continuing, including after a chat change.

1. [Owner's full audit mandate](sources/PROMPT-AUDITORIA-INTEGRAL.md)
   and [desktop phase review](sources/AUDITORIA-FASES-01-09.md).
   These are archived Spanish source documents. The current owner
   instructions supersede historical machine paths and permissions.
2. [Product quality evidence](../product-quality.md), [checkpoint](CHECKPOINT.md)
   and [role exercise script](sources/guia.md).
3. [Continuation pack](../continuation-pack/README.md), including the original
   mandate, scope, sequence, nine prompts and all amendments. Read all other
   commercial platform documents, sensor guides, root and nested contribution
   rules, and the original and received document sets in the mandate.
   Historical automation, hardware and publication instructions are inactive.

The owner wants a family-run local security product that a nontechnical
person can operate. Preserve Frigate as a standalone recorder. Keep commerce
configurable per business and independent of Frigate and OpenCV. Keep sensors
and AI optional. Never infer employee identity, performance or sale attribution
from video. Preserve alert delivery and footage before optimizing analytics.
Use Uruguayan Spanish with the owner and US English in new code and docs.

## Portable evidence

- [Single working matrix](matrix.csv) contains extracted source sentences,
  including repeated and compound criteria. Keep stable IDs and source lines.
  Split compound rows, link duplicates, add missing criteria from the audit
  mandate and other documents, and preserve existing evidence when editing.
  Do not regenerate over the working file. A sentence is not a feature.
  Reconcile every criterion against code and positive and negative evidence.
  Record revision, environment, attempts, result, limits, rollback and next step.
  The original desktop exported 8 complete, 31 partial, 1 externally blocked
  and 990 unassessed rows. Recheck even complete rows against the final build.
- [Document inventory](inventory.csv) and [static module inventory](modules.csv)
  are historical indexes, not proof of manual review or a runtime dependency
  graph. Extend them for newer changes. [Normalized transfer](normalized.csv)
  and [projection timings](projection.csv) describe prior local runs only.
- Open [visual comparison](visual/index.html) locally. The 4177 folders
  represent aa063a28d and 4178 represents afcf97583. The standalone light
  and dark PNGs are overview sheets. These are synthetic, pre-fix images.
  Do not use the Live loading indicator or invalid Review dates as evidence
  of working video or correct times. Capture fresh matched pairs separately.
- References to desktop logs in the CSV are historical. Raw logs, virtual
  environments, dependency caches, container layers and local databases
  are intentionally excluded. Reproduce checks on the laptop and link
  portable redacted evidence. Never use missing logs as proof.

## Scope and control points

Frigate before customization is `aa063a28da370fd4ef6951ed36f22256fec2be2a`.
Its child `b0c13d07b994d188eb19862dfce6f49ee99b9a3b` is the stable reference.
The received release is `afcf975831b908f751139e9c645688f7bb093195`.
Compare each to the current candidate. The first 15 desktop commits are
listed below in order. Use git show for exact paths and rollback boundaries.

~~~text
e4300e5e7 Separate certified hourly zone counts from dwell-only evidence in an offline projection
e93f7b95c Explain temporal counts and missing spatial coverage with a fixed legend
0286c6421 Verify committed continuation blobs against the received revision
1347e593c Refresh generated English labels for security alert settings
da5a31627 Exercise settings on phones and replace inherited fixed waits and empty assertions
8d7635ee5 Show observed hours first so mobile operators can find sparse counts
26c89cc53 Check recorded counts at nine widths in short viewports
2e692f3a4 Record synthetic lab checks, usability tasks and remaining release gates
624e018d3 Reject queue trials that trade a known peak for a different hit
e33d350c2 Reconcile split tenders and idempotent refunds across shifts independently
4215c8eb9 Record isolated recovery, recorder verification and full serial Linux rerun
67a3d420e Serve synthetic WebP stills and recent numeric review timestamps in browser fixtures
3e2e9888b Apply project formatting to the browser fixtures
822fda781 Apply review status only to submitted items after acknowledgement and retain failed selections
2fa566136 Support keyboard review selection and wrap actions on narrow screens
~~~

Prefer a disposable checkout of a known good revision for comparisons.
Revert individual causes in dependency order on a separate local branch
if rollback is necessary. Preserve evidence and user edits. Do not undo
the entire branch or roll back data by checking out older application code.

## Continuity protocol

Update CHECKPOINT.md and the same matrix after each bounded task, before
large output and before changing chats. Record the last implementation
commit, current branch and diff, new evidence and failures, exact next
commands, open decisions and safety limits. Use small local commits. Keep
the checkpoint commit separate or identify its parent to avoid self-reference.
A new chat must read the current checkout and local commits, including
unpublished work. A remote-only checkout can be older than local work.

If supported, start a successor chat in the same workspace before context
is exhausted. Transfer this file, the latest checkpoint and the owner's
current instructions. Stop the previous writer before the successor edits.
If unavailable, compact in place using the same files. Do not wait for
a warning to save progress. Never start a second writer or a scheduled job.
Do not count chat transfer as closing a requirement.
