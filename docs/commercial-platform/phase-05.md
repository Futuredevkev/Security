# Phase 5 local integration evidence

## Operating contract

Use only synthetic fixtures with the optional sales feature. In Sales and loyalty,
select the branch and register, open a shift and choose Imports. Review source
order, amounts, channel, references and errors against the original. Change the
source and preview again to correct errors. Explicitly approve the whole batch
only after checking every ticket. No preview writes a sale. The shift operator
must have effective register access. Supervisors can inspect the latest batch
in their scope and explicitly exclude the unposted remainder after reconciliation.

POST /api/v1/sales/import uses staff session, origin and CSRF checks. Provide
branch_id, register_id and action. For preview include source with kind and
payload string. Approval repeats those fields with action approve and the
returned token bound to that source and shift. Subsequent commands use the
returned token and revision. Status needs only scope and action status.

- CSV uses UTF-8, commas and a header. Example follows.
- XLSX uses base64, one sheet at xl/worksheets/sheet1.xml, contiguous A through
  D starting at row 1, simple shared or inline strings and literal numbers.
  No formula evaluation, macros, date conversion or network retrieval. Use text
  references to preserve leading zeros. Other package parts are ignored.
- OCR simulates extracted text only. Supply one field=value pair per line using
  the CSV field names. Always compare against the simulated original. There is
  no image recognition, image storage or confidence claim.
- pos-v1 simulates a provider delivery. Example follows. References must be
  stable across retries, providers and manual entry within a register. Use a
  provider prefix agreed with the operator. Amounts are positive integer minor
  units up to 100000000000 in the register currency. Channels are cash, card,
  transfer and other. No customer identity, loyalty, tax issuance, refund,
  historical backdating or shared redemption is inferred. Posting uses the
  current sales business day. Invoicing remains external.

```csv
reference,amount,channel,currency
SIM-001,2500,card,UYU
```

```json
{"version":"pos-v1","tickets":[{"reference":"SIM-001","amount":2500,"channel":"card","currency":"UYU"}]}
```

## Failure and recovery

One active batch per register, 50 tickets maximum. The JSON envelope is limited
to 8192 bytes including escaping. Payload limit is 7400 characters, at most
5550 decoded workbook bytes, 32 ZIP members and 128 KiB declared expanded size.
Grid parsing rejects elapsed time over one second after parsing. This is not a
preemptive timeout. Provider JSON is size and count bounded. The browser times
out at 15 seconds. No worker, polling loop or browser queue runs in the background.

Approve on the local service during simulated WAN loss. Each offline action
models one failed attempt. Three pause delivery until explicit retry. Sync
posts one ticket per action when connectivity is simulated as restored. The
new receipt, shift cash, ledger, audit, posting link and revision commit together.
Compare persisted linked sale counts and amounts with progress on every posting.
Repeated older revisions return current progress without advancing. After
a lost response or local restart check latest status before continuing.
A local service outage leaves operations unconfirmed. No distributed delivery
or actual provider acknowledgment is claimed.

Close is blocked while pending. A duplicate found after approval stops posting.
Compare original receipts with history, involve a supervisor, exclude outstanding
tickets explicitly and submit only verified missing receipts as a fresh source.
Never rename a duplicate to bypass review. Exclusion preserves posted sales.
Use ordinary reviewed reversals for posted mistakes. No raw files are saved.
Normalized rows remain until completion or exclusion, then only economic
summaries, source type, mapping, links and audit remain. Review pending batches
at shift end. No automatic deletion of accepted work. Retention periods and
physical erasure from backups require separate approval.

Back up before migration 008. Restore in isolation, freeze posting and compare
batch revisions, links and register receipts with independent source records
before resuming. Roll back with the phase 4 binary, bundle and matching schema
007 snapshot only after preserving later work for reconciliation.

## Checks and limits of evidence

- Commercial unittest discovery passed 95 tests on the settled schema. An
  earlier run overlapped migration edits and failed schema validation. The
  final three import tests passed again with additional peer cashier denials.
  They cover malformed sources, a synthetic worksheet and formula rejection,
  OCR review, simulated provider duplicate, stale approval, partial progress,
  duplicate retry, shift lock, branch denial, pause, resume and exclusion.
- A temporary schema 007 database migrated to 008. Ruff check and format,
  strict mypy, locale parity, ESLint, Prettier and both production builds passed.
  The imports Playwright scenario passed desktop, tablet and mobile against
  the in-process bridge, including a second run after the file picker fix.
- Independent read-only review found cashier disclosure, stranded pending work,
  malformed archive exceptions, currency drift and insufficient independent
  reconciliation. The reviewer verified corrections and reviewed UI and locales.
- Still pending are full integrated browser and Linux regression, representative
  load, hardware, actual OCR accuracy, legal and retention review, external
  provider authorization, authentication, mapping, delivery semantics, disaster
  recovery objectives and field trials. No production or pilot clearance.
